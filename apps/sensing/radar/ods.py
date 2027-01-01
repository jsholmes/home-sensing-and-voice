"""Decode one documented TI packet format from bytes already in memory.

Profile: 3D People Tracking 2.2.4, wall mount, Radar Toolbox 2.20.00.05, SDK 3.5.
Sources, conflicts and limits are in docs/ods-decoder.md. Nothing here opens a port.
Packets have no checksum, so a changed value that stays plausible goes unnoticed.
"""

import math
import struct
from collections import Counter
from dataclasses import dataclass

MAGIC = bytes.fromhex("0201040306050807")
HEADER = struct.Struct("<8s8I")
TLV = struct.Struct("<2I")
UNITS = struct.Struct("<5f")  # Elevation, azimuth, Doppler, range, SNR
POINT = struct.Struct("<bbhhH")  # Same order. TI disagrees on range's sign.

PLATFORM = 0xA6843
SDK = 0x0305  # Major and minor. Bugfix and build may vary.
MAX_POINTS = 300  # TI's limit for a wall mount
MAX_PACKET = 8192  # Our limit: 300 points and about 40 targets
CHUNK = 4096  # Input is taken in pieces this size to bound the buffer

POINTS, TARGETS, INDEX, HEIGHT, PRESENCE = 1020, 1010, 1011, 1012, 1021
TYPES = (POINTS, TARGETS, INDEX, HEIGHT, PRESENCE)


@dataclass(frozen=True, slots=True)
class RadarPoint:
    """Sensor axes in metres: x right, y along the boresight, z up."""

    x: float
    y: float
    z: float
    doppler: float  # Radial, m/s
    snr: float  # Ratio


@dataclass(frozen=True, slots=True)
class Packet:
    session: int  # Goes up only when the caller says the source restarted
    number: int
    offset: int  # Of its first byte, counting every byte ever fed
    cycles: int  # Device clock. Wraps, and is not comparable to host time.
    points: tuple[RadarPoint, ...]


@dataclass(frozen=True, slots=True)
class Mount:
    """Measured height and downward tilt. Assumes no roll or sideways tilt."""

    height_m: float
    down_tilt_deg: float

    def __post_init__(self) -> None:
        if not (0 <= self.height_m < math.inf and -90 <= self.down_tilt_deg <= 90):
            raise ValueError("mount needs a finite height and a tilt within 90 degrees")

    def room(self, p: RadarPoint) -> tuple[float, float, float]:
        tilt = math.radians(self.down_tilt_deg)
        sin, cos = math.sin(tilt), math.cos(tilt)
        return p.x, p.y * cos + p.z * sin, self.height_m - p.y * sin + p.z * cos


class _Reject(Exception):
    """The argument is one of a fixed set of reasons."""


def _pad(size: int) -> int:
    return (size + 31) // 32 * 32


def _header(data: bytes) -> tuple[int, int, int]:
    """Total length, point count and record count, if they can all be true at once."""
    _, version, total, platform, _, _, points, records, subframe = HEADER.unpack(data)
    if version >> 16 != SDK or platform != PLATFORM or subframe:
        raise _Reject("profile")
    if points > MAX_POINTS:
        raise _Reject("point count")
    if records > len(TYPES):
        raise _Reject("tlv count")
    least = _pad(HEADER.size + records * TLV.size + UNITS.size + points * POINT.size)
    if total % 32 or not least <= total <= MAX_PACKET or (records == 1 and total != least):
        raise _Reject("packet length")
    return total, points, records


def _length_ok(kind: int, length: int) -> bool:
    if kind == POINTS:
        return length >= UNITS.size and (length - UNITS.size) % POINT.size == 0
    if kind == INDEX:  # One byte per point of the previous packet
        return length <= MAX_POINTS
    if kind == PRESENCE:
        return length == 4
    return length % (112 if kind == TARGETS else 12) == 0


def _points(body: bytes) -> tuple[RadarPoint, ...]:
    units = UNITS.unpack_from(body)
    if not all(0 < unit < math.inf for unit in units):
        raise _Reject("point value")
    out = []
    for raw in POINT.iter_unpack(body[UNITS.size :]):
        el, az, doppler, reach, snr = (r * u for r, u in zip(raw, units))
        # The sensor faces forward. A negative range is where TI's types disagree.
        if reach < 0 or max(abs(el), abs(az)) > math.pi / 2:
            raise _Reject("point value")
        flat = reach * math.cos(el)
        out.append(RadarPoint(
            flat * math.sin(az), flat * math.cos(az), reach * math.sin(el), doppler, snr
        ))  # fmt: skip
    return tuple(out)


def _layout(data: bytearray) -> tuple[int, bytes] | None:
    """Total length and the point record, or None until all of it has arrived.

    Each record header is checked as it arrives. The last one settles the total, so a
    damaged total is never waited for.
    """
    if len(data) < HEADER.size:
        return None
    total, points, records = _header(data[: HEADER.size])
    at, found = HEADER.size, {}
    for _ in range(records):
        if at + TLV.size > total:
            raise _Reject("tlv length")
        if len(data) < at + TLV.size:
            return None
        kind, length = TLV.unpack_from(data, at)
        at += TLV.size
        if kind not in TYPES or kind in found:
            raise _Reject("tlv type")
        if length > total - at or not _length_ok(kind, length):
            raise _Reject("tlv length")
        if kind == POINTS and length != UNITS.size + points * POINT.size:
            raise _Reject("point count")
        found[kind] = slice(at, at + length)
        at += length
    if POINTS not in found:  # Silence about points is not a report of none
        raise _Reject("no points record")
    if _pad(at) != total:
        raise _Reject("packet length")
    return (total, bytes(data[found[POINTS]])) if len(data) >= total else None


def _swallowed(data: bytearray, total: int, final: bool) -> bool | None:
    """Did bytes go missing, so that this packet runs into the next one?

    The magic word alone can be ordinary payload. It counts only with a possible header
    behind it, or when it crosses the end of the packet. None means more bytes could
    tell. At the end of the stream, a matching SDK version is enough.
    """
    waiting = False
    at = data.find(MAGIC, 1, total)
    while at >= 0:
        head = data[at : at + HEADER.size]
        if len(head) == HEADER.size:
            try:
                _header(head)
                return True
            except _Reject:
                pass
        elif SDK.to_bytes(2, "little").startswith(bytes(head[10:12])):
            if final and len(head) >= 12:
                return True
            waiting = True
        at = data.find(MAGIC, at + 1, total)
    for inside in range(1, len(MAGIC)):
        tail = bytes(data[total - inside : total - inside + len(MAGIC)])
        if tail == MAGIC:
            return True
        waiting = waiting or MAGIC.startswith(tail)
    return None if waiting and not final else False


class Decoder:
    """Feed bytes in pieces of any size. The result does not depend on the pieces.

    Packet numbers must go up. A lower one may be a restart, a replay or damage, and
    the bytes cannot say which, so only the caller can declare a restart.
    """

    def __init__(self) -> None:
        self.session = 1
        self.duplicates = 0
        self.older = 0  # Well formed, but numbered below the last packet
        self.discarded = 0  # Bytes outside any well-formed packet
        self.rejects: Counter[str] = Counter()  # Per magic word tried, not per packet
        self.peak = 0  # Most bytes ever buffered
        self._buffer = bytearray()
        self._offset = 0  # Of the first buffered byte
        self._last: int | None = None

    @property
    def buffered(self) -> int:
        return len(self._buffer)

    def restart(self) -> None:
        """The source reopened. Empty any input of your own first: old bytes fed after
        this call cannot be told from new ones."""
        self._drop(len(self._buffer))
        self.session += 1
        self._last = None

    def feed(self, data: bytes) -> list[Packet]:
        out: list[Packet] = []
        start = 0
        while start < len(data):
            # A marker near the end may already have borrowed part of the next
            # chunk. Count that lookahead against the same buffer budget.
            room = MAX_PACKET + CHUNK - self.buffered
            assert room > 0  # Deciding a marker takes at most one more header
            end = start + min(CHUNK, room)
            self._buffer += data[start:end]
            start = end
            self.peak = max(self.peak, len(self._buffer))
            self._drain(out, final=False)
        return out

    def finish(self) -> list[Packet]:
        """No more bytes are coming. Give up on a cut packet and search behind it."""
        out: list[Packet] = []
        self._drain(out, final=True)
        return out

    def _take(self, count: int) -> None:
        del self._buffer[:count]
        self._offset += count

    def _drop(self, count: int) -> None:
        self._take(count)
        self.discarded += count

    def _drain(self, out: list[Packet], final: bool) -> None:
        buffer = self._buffer
        while True:
            start = buffer.find(MAGIC)
            if start < 0:  # Keep what could be the start of a split magic word
                keep = 0 if final else len(MAGIC) - 1
                self._drop(max(0, len(buffer) - keep))
                return
            self._drop(start)
            try:
                layout = _layout(buffer)
                if layout is None:
                    if final:
                        raise _Reject("cut short")
                    return
                total, body = layout
                points = _points(body)
                swallowed = _swallowed(buffer, total, final)
                if swallowed is None:
                    return
                if swallowed:
                    raise _Reject("overlap")
            except _Reject as reason:
                # Never skip by a length that may itself be damaged.
                self.rejects[str(reason)] += 1
                self._drop(1)
                continue
            number, cycles = struct.unpack_from("<2I", buffer, 20)
            if self._last is None or number > self._last:
                self._last = number
                out.append(Packet(self.session, number, self._offset, cycles, points))
            elif number == self._last:
                self.duplicates += 1
            else:
                self.older += 1
            self._take(total)


def explorer_frame(packet: Packet, acquired_ms: int, mount: Mount) -> dict[str, object]:
    """Unvalidated input for `stream.Receiver`, which still applies its own bounds.

    The caller supplies the time at which the byte at `packet.offset` arrived. Using the
    time of decoding instead would make a packet released late look current.
    """
    return {
        "session": f"run-{packet.session}",
        "seq": packet.number,
        "acquired_ms": acquired_ms,
        "points": [
            dict(zip("xyz", (round(v, 3) for v in mount.room(p)))) for p in packet.points
        ],
    }
