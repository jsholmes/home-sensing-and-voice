"""Fixed main-zone audio control for a commissioned TV input."""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import re
from contextlib import nullcontext
from dataclasses import dataclass
from xml.etree import ElementTree as ET

from . import television
from .home_model import Refusal, canonical_room, normalize, string

# Commissioned via a local file. No receiver address, path, command or source
# identifier is ever accepted from a tool argument.
DEVICE = "/goform/Deviceinfo.xml"
STATUS = "/goform/AppCommand.xml"
COMMANDS = (
    "GetAllZonePowerStatus",
    "GetAllZoneSource",
    "GetAllZoneVolume",
    "GetAllZoneMuteStatus",
    "GetRenameSource",
)
REQUEST = (
    "<?xml version='1.0' encoding='utf-8'?>\n<tx>"
    + "".join(f'<cmd id="1">{c}</cmd>' for c in COMMANDS)
    + "</tx>"
).encode()
MAX_BYTES = 160_000


@dataclass(frozen=True)
class Route:
    room: str
    host: str
    mac: str
    device: str
    movie: int
    ceiling: int


def load(folder, policy):
    """A missing or invalid add-on must never disable normal paired speech."""
    f = folder / "tv_audio.json"
    if not f.exists():
        return None
    if (
        f.is_symlink()
        or not f.is_file()
        or f.stat().st_mode & 0o077
        or f.stat().st_size > 2048
    ):
        raise ValueError("unsafe TV audio profile")
    r = Route(**json.loads(f.read_bytes()))
    if not isinstance(r.host, str):
        raise ValueError("invalid receiver")
    ip = ipaddress.IPv4Address(r.host)
    if not (
        any(
            ip in ipaddress.IPv4Network(net)
            for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
        )
        and string(r.room)
        and isinstance(r.mac, str)
        and re.fullmatch(r"[0-9a-f]{12}", r.mac)
        and isinstance(r.device, str)
        and r.device
        and policy.get("apple_tvs", {}).get(r.room) == r.device
        and policy.get("playback") is True
        and policy.get("follow_device_area") is True
        and type(r.ceiling) is int
        and type(r.movie) is int
        and 1 <= r.movie <= r.ceiling <= 65
    ):
        raise ValueError("invalid TV audio profile")
    return r


@dataclass(frozen=True)
class State:
    ticks: int
    muted: bool

    @property
    def level(self):
        # The commissioned controller uses a 0–100 slider. The receiver
        # uses 0–98 in half steps. Keep the receiver value exact for verification.
        return (self.ticks * 100 + 98) // 196


def ticks(level):
    return (level * 196 + 50) // 100


def parse_xml(raw):
    if (
        not raw
        or len(raw) > MAX_BYTES
        or b"<!DOCTYPE" in raw.upper()
        or b"<!ENTITY" in raw.upper()
        or b"\x00" in raw
    ):
        raise Refusal("unavailable")
    return ET.fromstring(raw)


def verify_identity(route, raw):
    root = parse_xml(raw)
    models = [(v.text or "").strip() for v in root.iter("ModelName")]
    macs = [(v.text or "").strip().lower() for v in root.iter("MacAddress")]
    if models != ["CINEMA 40"] or macs != [route.mac]:
        raise Refusal("changed")


def field(node, path):
    matches = node.findall(path)
    if len(matches) != 1 or not (matches[0].text or "").strip():
        raise Refusal("unavailable")
    return matches[0].text.strip()


def parse_state(raw):
    response = parse_xml(raw)
    if response.tag != "rx" or [c.tag for c in response] != ["cmd"] * len(COMMANDS):
        raise Refusal("unavailable")
    power, source, volume, mute, labels = response
    if field(power, "zone1") != "ON":
        raise Refusal("receiver_off")
    # Match both the physical input and the owner-assigned source. A changed
    # label, an ambiguous alias or an input change disarms the route.
    names = [
        (
            (entry.findtext("name") or "").strip(),
            (entry.findtext("rename") or "").strip().casefold(),
        )
        for entry in labels.findall("functionrename/list")
    ]
    if (
        field(source, "zone1/source") != "BD"
        or [n for n, label in names if label == "apple tv"] != ["Blu-ray"]
        or sum(n == "Blu-ray" for n, _ in names) != 1
    ):
        raise Refusal("other_input")
    return level_state(volume, mute)


def level_state(volume, mute):
    """Only called after validating the commissioned source and power."""
    if (
        field(volume, "zone1/state") != "variable"
        or field(volume, "zone1/disptype") != "ABSOLUTE"
        or field(volume, "zone1/limit") != "OFF"
    ):
        raise Refusal("changed")
    absolute, db = field(volume, "zone1/dispvalue"), field(volume, "zone1/volume")
    if not re.fullmatch(r"\d{1,2}(?:\.[05])?", absolute) or not re.fullmatch(
        r"-?\d{1,2}(?:\.[05])?", db
    ):
        raise Refusal("unavailable")
    units = int(float(absolute) * 2)
    muted = field(mute, "zone1").lower()
    if units > 196 or units != int(float(db) * 2) + 160 or muted not in ("on", "off"):
        raise Refusal("changed")
    return State(units, muted == "on")


async def http(route, path, data=None):
    from aiohttp import ClientSession, ClientTimeout

    # No shared cookies, redirects, proxy, persistent control connection or
    # application-level retry. Never occupy the receiver's remote-control socket.
    async with ClientSession(
        timeout=ClientTimeout(total=1.2), trust_env=False, auto_decompress=False
    ) as client:
        async with client.request(
            "POST" if data else "GET",
            f"http://{route.host}:8080{path}",
            data=data,
            allow_redirects=False,
            headers={"Connection": "close", "Accept-Encoding": "identity"},
        ) as reply:
            if reply.status != 200:
                raise Refusal("unavailable")
            buf = bytearray()
            async for chunk in reply.content.iter_chunked(16384):
                buf.extend(chunk)
                if len(buf) > MAX_BYTES:
                    raise Refusal("unavailable")
            return bytes(buf)


async def read(route):
    return parse_state(await http(route, STATUS, REQUEST))


def target(route, args, old):
    """Interpret movement on the controller's slider, never a guessed baseline."""
    action = args.get("action")
    value = args.get("value")
    if set(args) - {"action", "room", "value"} or (
        "value" in args and (type(value) is not int or not 0 <= value <= 100)
    ):
        raise Refusal("invalid")
    if action in ("status", "movie") and "value" not in args:
        return old.level if action == "status" else route.movie
    if action in ("up", "down"):
        n = 2 if value is None else value
        if not 1 <= n <= 10:
            raise Refusal("invalid")
        return max(0, old.level - n) if action == "down" else old.level + n
    if action in ("set", "lower_to", "raise_to") and value is not None:
        if (action == "lower_to" and value > old.level) or (
            action == "raise_to" and value < old.level
        ):
            raise Refusal("direction_conflict", level=old.level, requested=value)
        return value
    raise Refusal("invalid")


def current_tv(house, route, args):
    room = args.get("room", "here")
    if (
        not string(room)
        or canonical_room(room, house.here, house.aliases) != normalize(route.room)
        or house.here != route.room
        or house.policy.get("apple_tvs", {}).get(route.room) != route.device
    ):
        raise Refusal("wrong_room")
    room, player, remote = television.resolve(
        house, {"action": "status", "room": "here"}
    )
    if room != route.room:
        raise Refusal("changed")
    for entity, expected in (
        (player, ("playing", "paused", "idle", "buffering")),
        (remote, ("on",)),
    ):
        state = house.hass.states.get(entity)
        if not state or state.state not in expected or state.attributes.get("restored"):
            raise Refusal("unavailable")
    return player, remote


def resources(turn, args):
    house = turn.house
    policy = house.policy
    route = policy.get("tv_audio")
    if (
        not isinstance(route, Route)
        or policy.get("follow_device_area") is not True
        or policy.get("playback") is not True
        or not turn.origin
        or turn.origin
        != (policy.get("device_id"), policy.get("satellite_id"), route.room)
    ):
        raise Refusal("blocked")
    tv = current_tv(house, route, args)
    return route, tv


async def volume(turn, args, *, held=None, probe=False, baseline=None):
    """Read-only preflight and single guarded execution share the same checks."""
    house = turn.house
    route, tv = resources(turn, args)
    keys = (*tv, "receiver:" + route.mac)
    if held is not None and (held != (route, tv) or not set(keys) <= house.busy):
        raise Refusal("changed")
    # The bridge may request a repeat against a previous audio route. Bind the
    # exact operation and calibration, never a previous value of the receiver.
    args = dict(args)
    expected = args.pop("_expect", None)
    stamp = hashlib.sha256(
        json.dumps(
            [
                "tv-audio-v1",
                route.room,
                route.device,
                route.mac,
                tv,
                route.movie,
                route.ceiling,
                args.get("action"),
                args.get("value"),
            ],
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    if expected is not None and (expected != stamp or args.get("action") == "status"):
        raise Refusal("changed")

    def check():
        turn.check()
        house.verify()
        if resources(turn, args) != (route, tv):
            raise Refusal("changed")

    sent = False
    try:
        with house.reserve(keys) if held is None else nullcontext():
            async with asyncio.timeout(3.5):
                verify_identity(route, await http(route, DEVICE))
                old = await read(route)
                check()
                if baseline is not None and old != baseline:
                    raise Refusal("changed")
                level = target(route, args, old)
                info = dict(
                    source="apple_tv",
                    room=route.room,
                    unit="controller",
                    level=old.level,
                    muted=old.muted,
                )
                if args["action"] == "status":
                    return dict(info, status="ok", movie=route.movie)
                info["_binding"] = stamp
                if probe:
                    if old.muted:
                        raise Refusal("receiver_muted")
                    if level > route.ceiling and level > old.level:
                        raise Refusal("volume_limit")
                    return old
                if level == old.level:
                    return dict(
                        info,
                        status="ok",
                        before=old.level,
                        already=True,
                        confirmed=True,
                    )
                if old.muted:
                    raise Refusal("receiver_muted", level=old.level)
                if level > route.ceiling and level > old.level:
                    raise Refusal(
                        "volume_limit", level=old.level, maximum=route.ceiling
                    )
                desired = ticks(level)
                # A relative request must not overwrite another remote's change.
                if await read(route) != old:
                    raise Refusal("changed")
                check()
                sent = True
                await http(
                    route, f"/goform/formiPhoneAppVolume.xml?1+{desired / 2 - 80:.1f}"
                )
                for i in range(5):
                    if i:
                        await asyncio.sleep(0.11)
                    now = await read(route)
                    check()
                    if now.muted != old.muted:
                        break
                    if now.ticks == desired:
                        return dict(
                            info,
                            status="ok",
                            before=old.level,
                            level=now.level,
                            confirmed=True,
                        )
                    if now.ticks != old.ticks:
                        break
                return {"status": "unconfirmed"}
    except Refusal:
        if not sent:
            raise
    except Exception:
        if not sent:
            raise Refusal("unavailable") from None
    return {"status": "unconfirmed"}


async def receiver(turn, args):
    """A scoped active-source command. Never switch inputs or touch transport."""
    from . import savant, viewing

    house = turn.house
    action = args.get("action")
    source = args.get("source")
    if (
        set(args) - {"room", "source", "action", "value"}
        or args.get("room") != "here"
        or source not in ("current", "apple_tv", "game", "xbox", "ps5")
        or action
        not in ("status", "mute", "unmute", "down", "up", "set", "lower_to", "raise_to")
        or (action in ("status", "mute", "unmute")) != ("value" not in args)
        or action not in ("status", "mute", "unmute")
        and source not in ("game", "xbox", "ps5")
    ):
        raise Refusal("invalid")
    snapshot = viewing.resources(turn)
    keys, profile, route, ver = snapshot
    if (
        ver != 3
        or not isinstance(route, Route)
        or house.here != route.room
        or turn.origin
        != (house.policy.get("device_id"), house.policy.get("satellite_id"), route.room)
        or not all(
            house.policy.get(k) is True
            for k in ("playback", "native_assist", "follow_device_area")
        )
    ):
        raise Refusal("blocked")

    def check():
        turn.check()
        house.verify()
        if viewing.resources(turn) != snapshot or house.here != route.room:
            raise Refusal("changed")

    async def service():
        check()
        raw = await savant.exchange(house, "view-status", check)
        check()
        signals = viewing.signals(raw)
        if any(signals.values()):
            raise Refusal("other_input")
        if raw.get("status") == "ready" and "observed_source" not in raw:
            current = raw.get("source")
        elif raw.get("status") == "busy" and "source" not in raw:
            current = raw.get("observed_source")
        else:
            raise Refusal("other_input")
        if (
            current not in ("apple_tv", "ps5", "xbox")
            or current not in profile.inputs
            or not (
                source in ("current", current)
                or source == "game"
                and current in ("ps5", "xbox")
            )
        ):
            raise Refusal("other_input")
        return current

    async def observe(expected):
        check()
        raw = await http(route, STATUS, REQUEST)
        viewing.verify_input(raw, profile.inputs, expected)
        reply = parse_xml(raw)
        check()
        return level_state(reply[2], reply[3])

    sent = False
    try:
        with house.reserve(keys):
            async with asyncio.timeout(5.4):
                current = await service()
                verify_identity(route, await http(route, DEVICE))
                old = await observe(current)
                info = dict(
                    source=current,
                    room=route.room,
                    unit="controller",
                    level=old.level,
                    muted=old.muted,
                )
                if action == "status":
                    return dict(info, status="ok")
                if action in ("mute", "unmute"):
                    if action == "unmute" and old.ticks > ticks(route.ceiling):
                        raise Refusal("volume_limit", maximum=route.ceiling)
                    desired = State(old.ticks, action == "mute")
                    path = "/goform/formiPhoneAppMute.xml?1+" + (
                        "MuteOn" if desired.muted else "MuteOff"
                    )
                else:
                    if old.muted:
                        raise Refusal("receiver_muted")
                    level = target(
                        route, {"action": action, "value": args["value"]}, old
                    )
                    if level > route.ceiling and level > old.level:
                        raise Refusal("volume_limit", maximum=route.ceiling)
                    desired = old if level == old.level else State(ticks(level), False)
                    path = f"/goform/formiPhoneAppVolume.xml?1+{desired.ticks / 2 - 80:.1f}"
                if await service() != current or await observe(current) != old:
                    raise Refusal("changed")
                if old == desired:
                    return dict(
                        info,
                        status="ok",
                        already=True,
                        confirmed=True,
                        before=old.level,
                    )
                check()
                sent = True
                await http(route, path)
                for attempt in range(5):
                    if attempt:
                        await asyncio.sleep(0.11)
                    now = await observe(current)
                    if now == desired:
                        if await service() != current:
                            break
                        check()
                        return dict(
                            info,
                            status="ok",
                            before=old.level,
                            level=now.level,
                            muted=now.muted,
                            confirmed=True,
                        )
                    if now != old:
                        break
    except Refusal:
        if not sent:
            raise
    except Exception:
        if not sent:
            raise Refusal("unavailable") from None
    return {"status": "unconfirmed"}


def protect_speaker(steps, policy):
    """An inactive Sonos port is not the amplifier for a television."""
    route = policy.get("tv_audio")
    if not isinstance(route, Route):
        return
    for step in steps:
        if step.kind == "speaker" and step.action in ("volume", "mute", "unmute"):
            for p in step.targets:
                if p.room == route.room and p.state != "playing":
                    raise Refusal("inactive_sonos")
