"""The adapter initiates a short, mutually authenticated tool channel per turn."""

import asyncio
import json
import re
import ssl
from pathlib import Path
from urllib.parse import urlsplit

from wyoming.event import Event, async_read_event, async_write_event


def station_targets(policy: dict) -> dict[str, str]:
    """Only an operator may mark a public stream for Sonos radio transport."""
    stations = policy.get("stations", {})
    radio = policy.get("sonos_radio_stations", [])
    if (
        not isinstance(stations, dict)
        or not isinstance(radio, list)
        or any(not isinstance(name, str) or name not in stations for name in radio)
    ):
        raise ValueError("invalid Sonos radio list")
    targets = {}
    for name, uri in stations.items():
        if not isinstance(uri, str) or not uri:
            raise ValueError("invalid station")
        parts = urlsplit(uri)
        if (
            parts.scheme != "https"
            or not parts.hostname
            or parts.username is not None
            or parts.password is not None
            or parts.query
            or parts.fragment
        ):
            raise ValueError("invalid station")
        # Match SoCo's force_radio conversion without retrying a failed play.
        targets[name] = (
            parts._replace(scheme="x-rincon-mp3radio").geturl()
            if name in radio
            else uri
        )
    return targets


def load_policy(folder: Path, pair: dict):
    if not folder.exists():
        return None
    policy = json.loads((folder / "policy.json").read_text())
    if not all(
        policy.get(k) == pair[k] for k in ("device_id", "satellite_id", "host", "port")
    ):
        raise ValueError("policy does not match pair")
    if not policy.get("room") or not isinstance(policy["room"], str):
        raise ValueError("missing room")
    aliases = policy.get("room_aliases", {})
    if not isinstance(aliases, dict) or any(
        not isinstance(n, str) or not n.strip() or len(n) > 80
        for n in (*aliases, *aliases.values())
    ):
        raise ValueError("invalid room aliases")
    for eid, label in policy.get("players", {}).items():
        if (
            not re.fullmatch(r"media_player\.[a-z0-9_]+", eid)
            or not isinstance(label, str)
            or not label
        ):
            raise ValueError("invalid player")
    policy["stations"] = station_targets(policy)
    # Keep site identity out of the provider, logs and general policy file.
    policy.pop("tv_audio", None)
    if (folder / "tv_audio.json").exists():
        from . import tv_audio

        try:
            policy["tv_audio"] = tv_audio.load(folder, policy)
        except (OSError, ValueError, TypeError, AttributeError):
            import logging

            logging.getLogger(__name__).warning(
                "TV audio profile invalid, receiver control disabled"
            )
    policy.pop("viewing", None)
    if (folder / "viewing.json").exists():
        from . import viewing

        try:
            policy["viewing"] = viewing.load(folder, policy)
        except (OSError, ValueError, TypeError, AttributeError):
            import logging

            logging.getLogger(__name__).warning(
                "Viewing profile invalid, AV services disabled"
            )
    policy.pop("panel", None)
    if (folder / "panel.json").exists():
        from . import viewing

        try:
            policy["panel"] = viewing.load_panel(folder, policy)
        except (OSError, ValueError, TypeError, AttributeError):
            import logging

            logging.getLogger(__name__).warning(
                "Invalid fixed display profile, panel shutdown disabled"
            )
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.load_verify_locations(cafile=str(folder / "bridge.pem"))
    ctx.load_cert_chain(folder / "adapter.pem", folder / "adapter.key")
    return policy, ctx


class Channel:
    def __init__(self):
        self.reader = None
        self.writer = None

    async def open(self, pair, tls):
        async with asyncio.timeout(3):
            self.reader, self.writer = await asyncio.open_connection(
                pair["host"], pair["port"], limit=32768
            )
            if tls:
                await self.write(Event(type="paired-tls"))
                ack = await self.read()
                if not ack or ack.type != "paired-ready":
                    raise ValueError("missing secure bridge")
                await self.writer.start_tls(
                    tls, server_hostname="voice-bridge.local", ssl_handshake_timeout=2
                )

    async def read(self):
        return await async_read_event(self.reader)

    async def write(self, event):
        await async_write_event(event, self.writer)

    def close(self):
        if self.writer:
            self.writer.close()

    async def serve(self, ref, dispatch, arm=None):
        """Only the socket which just produced a valid STT receipt can ask."""
        try:
            async with asyncio.timeout(26):
                index = 1
                while index <= 5 or arm is not None:
                    req = await self.read()
                    if not req:
                        return
                    obj = req.data
                    if req.type == "paired-listen":
                        if arm is None or req.payload or obj != {"turn": ref}:
                            return
                        ready = arm() is True
                        arm = None
                        await self.write(
                            Event(
                                type="paired-listen-ready",
                                data={"turn": ref, "ready": ready},
                            )
                        )
                        continue
                    if (
                        index > 5
                        or req.type != "paired-call"
                        or req.payload
                        or not isinstance(obj, dict)
                        or obj.get("turn") != ref
                        or obj.get("seq") != index
                        or obj.get("name")
                        not in {
                            "light_status",
                            "music",
                            "home_status",
                            "home_history",
                            "home_control",
                            "room_prepare",
                            "room_lighting",
                            "movie_volume",
                            "exit_path",
                            "tv_position",
                            "movie_night",
                            "room_run",
                            "combined_control",
                            "television",
                            "tv_volume",
                            "viewing_session",
                            "timer",
                            "shopping",
                        }
                        or len(json.dumps(obj)) > 2400
                    ):
                        return
                    try:
                        async with asyncio.timeout(
                            12.5
                            if obj["name"] == "tv_position"
                            and isinstance(obj.get("args"), dict)
                            and obj["args"].get("action") == "move_movie"
                            else 9
                            if obj["name"] in ("room_run", "movie_night", "exit_path")
                            or (
                                obj["name"] == "television"
                                and isinstance(obj.get("args"), dict)
                                and obj["args"].get("action") == "launch_title"
                            )
                            or (
                                obj["name"] == "music"
                                and isinstance(obj.get("args"), dict)
                                and {"dim", "volume", "if_idle"}.intersection(
                                    obj["args"]
                                )
                            )
                            else 6
                            if obj["name"]
                            in (
                                "home_control",
                                "viewing_session",
                                "room_lighting",
                                "movie_volume",
                                "tv_position",
                                "tv_volume",
                            )
                            else 4
                        ):
                            data = await dispatch(obj["name"], obj.get("args"))
                    except Exception:
                        # A transport timeout may happen after a command has reached a player.
                        data = {"status": "unconfirmed"}
                    await self.write(
                        Event(
                            type="paired-result",
                            data={"turn": ref, "seq": index, "result": data},
                        )
                    )
                    index += 1
        except (OSError, TimeoutError, ValueError, asyncio.IncompleteReadError):
            return
        finally:
            self.close()
