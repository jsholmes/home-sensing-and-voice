"""On-demand projections and the complete set of allowed playback operations."""

import asyncio
import re
from typing import NamedTuple
from collections import Counter, deque

RATE = 32000
WINDOW = 4
PRE_ROLL = 0.55
TRANSPORT = {
    "pause": "media_pause",
    "stop": "media_stop",
    "resume": "media_play",
    "next": "media_next_track",
    "previous": "media_previous_track",
}
PLAYING = {"playing", "buffering"}


async def speech_gate(stream, started):
    """Hold only recent PCM locally and emit nothing until local VAD fires."""
    recent = deque()
    count = total = 0
    source = aiter(stream)
    deadline = asyncio.get_running_loop().time() + WINDOW
    while total < WINDOW * RATE:
        try:
            async with asyncio.timeout_at(deadline):
                frame = await anext(source)
        except (StopAsyncIteration, TimeoutError):
            return
        total += len(frame)
        recent.append(frame)
        count += len(frame)
        while len(recent) > 1 and count > PRE_ROLL * RATE:
            count -= len(recent.popleft())
        if started():
            for part in recent:
                yield part
            async for part in source:
                yield part
            return


def clean(value):
    return " ".join(value.split())[:90] if isinstance(value, str) else ""


def key(value):
    label = re.sub(r"[^\w ]", " ", clean(value).casefold(), flags=re.UNICODE)
    return " ".join(label.split()).removeprefix("the ")


def match(names, room):
    """Exact normalization and unambiguous Room suffixes only."""
    target = key(room)
    if not target or target in {"all", "everywhere", "every room", "everything"}:
        return None
    exact = [n for n in names if key(n) == target]
    if exact:
        return exact[0] if len(exact) == 1 else None
    options = [
        n for n in names if key(n).removesuffix(" room") == target.removesuffix(" room")
    ]
    return options[0] if len(options) == 1 else None


def light_status(rows, room, here):
    groups = {}
    for area, name, state in rows:
        groups.setdefault(area, []).append((name, state))
    if not groups:
        return {"status": "unavailable"}
    if key(room) in {"all", "everywhere", "whole house", "entire house", "all rooms"}:
        counts = {
            label: Counter(s if s in ("on", "off") else "unknown" for _, s in members)
            for label, members in groups.items()
        }
        total = sum(counts.values(), Counter())
        return {
            "status": "ok",
            "on": total["on"],
            "off": total["off"],
            "unknown": total["unknown"],
            "rooms_with_lights_on": {r: v["on"] for r, v in counts.items() if v["on"]},
            "rooms_with_unknowns": {
                r: v["unknown"] for r, v in counts.items() if v["unknown"]
            },
        }
    area = match(groups, here if key(room) == "here" else room)
    if not area:
        return {"status": "unknown_room"}
    rows = groups[area]
    return {
        "status": "ok",
        "room": area,
        "on": [clean(n) for n, s in rows if s == "on"],
        "off": [clean(n) for n, s in rows if s == "off"],
        "unknown": [clean(n) for n, s in rows if s not in ("on", "off")],
    }


class UnsupportedMedia(Exception):
    """The renderer explicitly refused the media format."""


class Selection(NamedTuple):
    eid: str
    zone: str
    action: str
    service: str
    data: dict
    station: str | None


class Household:
    """Fresh per verified turn. No generic service, entity, volume or URL parameter."""

    def __init__(
        self,
        here,
        lights,
        players,
        act,
        *,
        stations=None,
        fallback=None,
        allow_playback=False,
    ):
        self.here = here
        self.lights = lights
        self.players = players
        self.act = act
        self.stations = stations or {}
        self.fallback = fallback
        self.allow_playback = allow_playback
        self.sent = False
        self._play_target = None
        self._playing_or_pending = False

    @property
    def suppress_listening(self):
        """Check late starts both when arming and before accepting more speech."""
        if self._play_target is None:
            return False
        if self._playing_or_pending:
            return True
        entry = self.players().get(self._play_target)
        player = entry[1] if entry else None
        return (
            player is None
            or player.state not in {"idle", "paused", "off", "standby", "stopped"}
            or player.attributes.get("group_members") != [self._play_target]
        )

    async def call(self, name, args):
        result = self.resolve(name, args)
        return await self.send(result) if isinstance(result, Selection) else result

    def resolve(self, name, args):
        if not isinstance(args, dict) or any(
            not isinstance(v, str) or not 0 < len(v) <= 120 for v in args.values()
        ):
            return {"status": "invalid"}
        room = args.get("room", "here")
        if name == "light_status" and args.keys() <= {"room"}:
            return light_status(self.lights(), room, self.here)
        if name != "music" or args.keys() - {"room", "action", "station", "spotify"}:
            return {"status": "unsupported"}
        action = args.get("action")
        if action not in {"status", "play", "stations", *TRANSPORT}:
            return {"status": "unsupported"}
        station = args.get("station")
        item = args.get("spotify")
        if (station or item) and (action != "play" or (station and item)):
            return {"status": "invalid"}
        if action == "stations":
            return {"status": "ok", "stations": list(self.stations)}
        players = self.players()
        if action == "status" and key(room) in {"all", "everywhere", "all rooms"}:
            return {
                "status": "ok",
                "players": {
                    n: p.state if p else "unavailable" for n, p in players.values()
                },
            }
        zone = match(
            [n for n, p in players.values()], self.here if key(room) == "here" else room
        )
        if not zone:
            return {"status": "unknown_room"}
        eid, p = next((eid, p) for eid, (n, p) in players.items() if n == zone)
        if not p or p.state in {"unavailable", "unknown", "off"}:
            return {"status": "unavailable"}
        attrs = p.attributes
        grouped = attrs.get("group_members") != [eid]
        if action == "status":
            info = {
                "status": "ok",
                "room": zone,
                "state": p.state,
                "grouped": grouped,
                "muted": attrs.get("is_volume_muted") is True,
            }
            if p.state in PLAYING | {"paused"}:
                info.update(
                    title=clean(attrs.get("media_title")),
                    artist=clean(attrs.get("media_artist")),
                )
            return info
        if not self.allow_playback:
            return {"status": "read_only"}
        if self.sent:
            return {"status": "already_sent"}
        if grouped:
            return {"status": "grouped"}
        data = {}
        if action == "play" and not station and not item:
            if p.state in PLAYING:
                return {"status": "already_playing", "room": zone}
            if (
                p.state == "paused"
                or attrs.get("queue_size")
                or attrs.get("media_content_id")
            ):
                action = "resume"
            elif self.fallback:
                station = self.fallback
            else:
                return {"status": "empty", "ask": "what music"}
        if action in {"resume", "play", "next", "previous"}:
            volume = attrs.get("volume_level")
            if (
                attrs.get("is_volume_muted") is not False
                or type(volume) not in (int, float)
                or not 0 < volume <= 0.5
            ):
                return {"status": "check_volume"}
        if action == "play":
            service = "play_media"
            if item and re.fullmatch(r"(track|album|playlist)/[A-Za-z0-9]{22}", item):
                # Only bridge-resolved catalog links. Insert, never clear a queue.
                data = {
                    "media_content_id": "https://open.spotify.com/" + item,
                    "media_content_type": "music",
                    "enqueue": "play",
                }
            elif station and (label := match(self.stations, station)):
                data = {
                    "media_content_id": self.stations[label],
                    "media_content_type": "music",
                }
            else:
                return {"status": "not_found"}
        else:
            if (
                action == "resume"
                and p.state not in PLAYING | {"paused"}
                and not (attrs.get("queue_size") or attrs.get("media_content_id"))
            ):
                return {"status": "empty"}
            service = TRANSPORT[action]
        return Selection(eid, zone, action, service, data, station)

    async def send(self, selection):
        if self.sent or not self.allow_playback:
            return {"status": "blocked"}
        eid, zone, action, service, data, station = selection
        self.sent = True
        if action not in {"pause", "stop"}:
            self._play_target = eid
        self._playing_or_pending = True
        observed = False
        try:
            observed = await self.act(eid, service, data)
        except UnsupportedMedia:
            return {"status": "failed", "room": zone, "reason": "unsupported_format"}
        finally:
            # Do not latch a failed or timed-out write as successful playback.
            # Keep the one-write guard even on a definitive refusal.
            self._playing_or_pending = observed is True
        result = {
            "status": "ok" if observed is True else "sent",
            "action": action,
            "room": zone,
        }
        if station:
            result["selection"] = station
        return result
