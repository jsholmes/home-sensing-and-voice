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
    session: int  # Goes up at each restart
    number: int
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


def _packet_length(header: bytes) -> int:
    """Check everything the header alone can show, before waiting for the rest."""
    _, version, total, platform, _, _, points, tlvs, subframe = HEADER.unpack(header)
    if version >> 16 != SDK or platform != PLATFORM or subframe:
        raise _Reject("profile")
    if total % 32 or not HEADER.size <= total <= MAX_PACKET:
        raise _Reject("packet length")
    if points > MAX_POINTS:
        raise _Reject("point count")
    if tlvs > len(TYPES):
        raise _Reject("tlv count")
    return total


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


def _parse(data: bytes) -> tuple[int, int, tuple[RadarPoint, ...]]:
    """A whole packet or none of it."""
    if data.find(MAGIC, 1) >= 0:
        raise _Reject("overlap")  # Bytes went missing and the next packet was swallowed
    _, _, total, _, number, cycles, count, tlvs, _ = HEADER.unpack_from(data)
    bodies: dict[int, bytes] = {}
    at = HEADER.size
    for _ in range(tlvs):
        if at + TLV.size > total:
            raise _Reject("tlv length")
        kind, length = TLV.unpack_from(data, at)
        at += TLV.size
        if kind not in TYPES or kind in bodies:
            raise _Reject("tlv type")
        if length > total - at or not _length_ok(kind, length):
            raise _Reject("tlv length")
        bodies[kind] = data[at : at + length]
        at += length
    if (at + 31) // 32 * 32 != total:
        raise _Reject("packet length")
    body = bodies.get(POINTS)
    if count != (0 if body is None else (len(body) - UNITS.size) // POINT.size):
        raise _Reject("point count")
    return number, cycles, () if body is None else _points(body)


class Decoder:
    """Feed bytes in pieces of any size. The result does not depend on the pieces.

    A lower packet number may be a restart or damage, so it is withheld until the
    next number follows it. Call `restart` when the source is known to have reopened.
    """

    def __init__(self) -> None:
        self.session = 1
        self.duplicates = 0
        self.withheld = 0  # Lower numbers, kept back whether or not a restart followed
        self.discarded = 0  # Bytes outside any well-formed packet
        self.rejects: Counter[str] = Counter()
        self.peak = 0  # Most bytes ever buffered
        self._buffer = bytearray()
        self._last: int | None = None
        self._candidate: int | None = None

    @property
    def buffered(self) -> int:
        return len(self._buffer)

    def restart(self) -> None:
        self._drop(len(self._buffer))
        if self._last is not None:
            self.session += 1
        self._last = self._candidate = None

    def feed(self, data: bytes) -> list[Packet]:
        out: list[Packet] = []
        for start in range(0, len(data), CHUNK):
            self._buffer += data[start : start + CHUNK]
            self.peak = max(self.peak, len(self._buffer))
            self._drain(out)
        return out

    def _drop(self, count: int) -> None:
        del self._buffer[:count]
        self.discarded += count

    def _drain(self, out: list[Packet]) -> None:
        buffer = self._buffer
        while True:
            start = buffer.find(MAGIC)
            if start < 0:  # Keep what could be the start of a split magic word
                self._drop(max(0, len(buffer) - len(MAGIC) + 1))
                return
            self._drop(start)
            if len(buffer) < HEADER.size:
                return
            try:
                total = _packet_length(bytes(buffer[: HEADER.size]))
                if len(buffer) < total:
                    return
                number, cycles, points = _parse(bytes(buffer[:total]))
            except _Reject as reason:
                # Never skip by a length that may itself be damaged.
                self.rejects[str(reason)] += 1
                self._drop(1)
                continue
            del buffer[:total]
            if self._in_order(number):
                out.append(Packet(self.session, number, cycles, points))

    def _in_order(self, number: int) -> bool:
        candidate, self._candidate = self._candidate, None
        if self._last is not None and number <= self._last:
            if number == self._last:
                self.duplicates += 1
                return False
            if candidate is None or number != candidate + 1:
                self._candidate = number
                self.withheld += 1
                return False
            self.session += 1
        self._last = number
        return True


def explorer_frame(packet: Packet, acquired_ms: int, mount: Mount) -> dict[str, object]:
    """Unvalidated input for `stream.Receiver`, which still applies its own bounds.

    The packet has no usable acquisition time, so the caller supplies one.
    """
    return {
        "session": f"run-{packet.session}",
        "seq": packet.number,
        "acquired_ms": acquired_ms,
        "points": [
            dict(zip("xyz", (round(v, 3) for v in mount.room(p)))) for p in packet.points
        ],
    }
