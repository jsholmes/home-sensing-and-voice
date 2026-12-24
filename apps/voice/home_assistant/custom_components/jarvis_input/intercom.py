"""An ephemeral half-duplex intercom. Knows nothing about Assist or a model."""

import asyncio
import base64
import io
import math
import re
import struct
import time
import wave
from dataclasses import dataclass, field

HZ = 16000
SECOND = HZ * 2
SEND = 15
REPLY = 12
LEASE = 6
MAX_ROOMS = 16
END = {
    "sent",
    "replied",
    "quiet",
    "busy",
    "muted",
    "missing",
    "unavailable",
    "offline",
    "failed",
    "timeout",
    "cancelled",
    "unpaired",
}


def tone(notes):
    """Short click-free two-note cue followed by a small acoustic gap."""
    out = bytearray()
    for freq in notes:
        for n in range(2150):
            sample = (
                8300
                * math.sin(math.pi * n / 2150) ** 2
                * math.sin(math.tau * freq * n / HZ)
            )
            out.extend(struct.pack("<h", round(sample)))
    return bytes(out) + bytes(2400)


INCOMING = tone((784, 588))
LISTEN = tone((660, 880))


def message_wav(pcm, prompt=None, *, listen=True, intro=True):
    """The outgoing audio is always in the caller's own voice."""
    with io.BytesIO() as data:
        with wave.open(data, "wb") as f:
            f.setparams((1, 2, HZ, 0, "NONE", "PCM"))
            if intro:
                f.writeframes(INCOMING + bytes(3200))
            f.writeframes(pcm + bytes(4800))
            if prompt is not None:
                f.writeframes(prompt + bytes(1600))
                if listen:
                    f.writeframes(LISTEN)
        return data.getvalue()


@dataclass(frozen=True)
class Room:
    key: str
    name: str
    state: str = "ready"

    def public(self):
        return {"key": self.key, "name": self.name, "state": self.state}


@dataclass
class Leg:
    room: Room
    reply: bool
    phase: str = "playing"
    pcm: bytearray = field(default_factory=bytearray, repr=False)
    closed: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task | None = field(default=None, repr=False)

    def append(self, frame):
        if self.closed.is_set() or self.phase not in ("listening", "talking"):
            return False
        self.phase = "talking"
        self.pcm.extend(frame[: SECOND * REPLY - len(self.pcm)])
        return len(self.pcm) < SECOND * REPLY

    def clear(self):
        self.closed.set()
        self.pcm.clear()
        if self.phase not in END:
            self.phase = "cancelled"

    async def run(self, play, clip):
        try:
            async with asyncio.timeout(52):
                await play(self, clip)
            if self.phase not in END:
                self.phase = "replied" if self.pcm else "quiet"
        except TimeoutError:
            self.phase = "timeout"
        except Exception:  # noqa: BLE001 - failure in one room must not abort a broadcast
            self.phase = "failed"
        finally:
            self.closed.set()


@dataclass
class Session:
    who: str
    key: str
    legs: list[Leg]
    timeout: asyncio.TimerHandle | None = None

    def poll(self, offsets):
        if not isinstance(offsets, dict):
            raise TypeError("offsets")
        rooms = []
        for leg in self.legs:
            offset = offsets.get(leg.room.key, 0)
            if type(offset) is not int or not 0 <= offset <= len(leg.pcm) or offset % 2:
                raise ValueError("offset")
            row = dict(leg.room.public(), phase=leg.phase, offset=offset)
            # Retry-safe cursors. Bound every response even for a large broadcast.
            size = (360000 // len(self.legs)) & ~1
            if leg.pcm[offset:]:
                row["audio"] = base64.b64encode(
                    leg.pcm[offset : offset + size]
                ).decode()
            row["more"] = len(leg.pcm) > offset + size
            rooms.append(row)
        return {
            "rooms": rooms,
            "done": all(r["phase"] in END and not r["more"] for r in rooms),
        }


class Hub:
    """One active caller. Each room gets its own finite, explicitly invited turn."""

    def __init__(self, rooms, play, spawn, mode="button"):
        if mode not in ("button", "chime", "send"):
            raise ValueError("invalid reply policy")
        self.rooms, self.play, self.spawn, self.mode = rooms, play, spawn, mode
        self.active = None
        self.recent = {}

    def close(self):
        session, self.active = self.active, None
        if session:
            if session.timeout:
                session.timeout.cancel()
            for leg in session.legs:
                # The device may already have downloaded the announcement. Leave
                # its STT-only guard in place until HA drains the closing exchange.
                leg.clear()

    def handle(self, who, data):
        if not who or type(data) is not dict:
            raise ValueError("access")
        op = data.get("op")
        if op == "rooms":
            return {
                "rooms": [room.public() for room in self.rooms()],
                "mode": self.mode,
            }
        key = data.get("call")
        if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{32}", key):
            raise ValueError("call")
        if op == "send":
            return self.start(who, key, data)
        session = self.active
        if not session or session.who != who or session.key != key:
            raise ValueError("expired")
        if op == "cancel":
            self.close()
            return {"done": True}
        if op != "poll":
            raise ValueError("invalid")
        result = session.poll(data.get("offsets", {}))
        session.timeout.cancel()
        session.timeout = asyncio.get_running_loop().call_later(LEASE, self.close)
        return result

    def start(self, who, key, data):
        now = time.monotonic()
        self.recent = {k: t for k, t in self.recent.items() if t > now - 60}
        if self.active or key in self.recent or len(self.recent) >= 20:
            raise ValueError("busy")
        target, reply, audio = (data.get(k) for k in ("target", "reply", "audio"))
        if type(reply) is not bool or (reply and self.mode == "send"):
            raise ValueError("mode")
        if (
            not isinstance(target, str)
            or not isinstance(audio, str)
            or len(audio) > 640000
        ):
            raise ValueError("invalid")
        pcm = base64.b64decode(audio, validate=True)
        if len(pcm) % 2 or not SECOND // 5 <= len(pcm) <= SECOND * SEND or not any(pcm):
            raise ValueError("audio")
        rooms = [r for r in self.rooms() if target in (r.key, "all")]
        if (
            not rooms
            or len(rooms) > MAX_ROOMS
            or len({r.key for r in rooms}) != len(rooms)
        ):
            raise ValueError("room")
        if any(r.state not in END | {"ready"} for r in rooms):
            raise ValueError("state")
        legs = [
            Leg(r, reply, "playing" if r.state == "ready" else r.state) for r in rooms
        ]
        if not any(leg.phase == "playing" for leg in legs):
            raise ValueError("unavailable")
        self.recent[key] = now
        self.active = session = Session(who, key, legs)
        session.timeout = asyncio.get_running_loop().call_later(LEASE, self.close)
        for leg in legs:
            if leg.phase == "playing":
                leg.task = self.spawn(leg.run(self.play, pcm))
        return session.poll({})
