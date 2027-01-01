"""Invented ODS packets for tests and the explorer. Nothing was captured from a board.

The layout is written out again here rather than imported from the decoder, so that
one wrong constant cannot cancel itself out.
"""

import math
import struct
from bisect import bisect_right
from collections.abc import Iterable, Sequence

from .ods import Decoder, Mount, Packet, explorer_frame
from .scenes import DELAY_MS, END_MS, TICK_MS, Delivery, Scene, cloud

MOUNT = Mount(height_m=2.0, down_tilt_deg=10.0)  # Invented, within TI's advice
ANGLE, DOPPLER, RANGE, SNR = 0.01, 0.01, 0.00025, 0.04  # Invented units
RESTART_MS = 10_000

Xyz = tuple[float, float, float]


def tlv(kind: int, body: bytes) -> bytes:
    return struct.pack("<II", kind, len(body)) + body


def packet(number: int, points: Sequence[Xyz], extra: Iterable[bytes] = ()) -> bytes:
    """Points are in sensor axes. An empty list still sends the point record."""
    body = struct.pack("<fffff", ANGLE, ANGLE, DOPPLER, RANGE, SNR)
    for x, y, z in points:
        reach = math.sqrt(x * x + y * y + z * z)
        body += struct.pack(
            "<bbhHH", round(math.asin(z / reach) / ANGLE), round(math.atan2(x, y) / ANGLE),
            0, round(reach / RANGE), 500,
        )  # fmt: skip
    records = [tlv(1020, body), *extra]
    data = b"".join(records)
    size = 40 + len(data)
    total = size + -size % 32
    header = struct.pack(
        "<HHHHIIIIIIII", 0x0102, 0x0304, 0x0506, 0x0708, 0x03050004, total, 0xA6843,
        number, number * 50_000_000 % 2**32, len(points), len(records), 0,
    )  # fmt: skip
    return header + data + bytes(total - size)


def walk_points(at: int) -> list[Xyz]:
    """The explorer's scripted walk, moved from room to sensor axes."""
    tilt = math.radians(MOUNT.down_tilt_deg)
    sin, cos = math.sin(tilt), math.cos(tilt)
    out = []
    for p in cloud(at):
        y, up = p["y"], p["z"] - MOUNT.height_m
        out.append((p["x"], y * cos - up * sin, y * sin + up * cos))
    return out


def _wire(at: int, faults: bool) -> bytes:
    restarted = faults and at >= RESTART_MS
    data = packet((at - RESTART_MS if restarted else at) // TICK_MS, walk_points(at))
    if not faults:
        return data
    if at == 2000:
        return data + data  # Sent twice
    if at == 2500:
        return b"\x02\x01\x04noise" + data
    if 4000 <= at < 6000:  # Bad TLV type, impossible length, then cut short
        return (
            data[:40] + b"\xff" + data[41:],
            data[:12] + b"\xff\xff\xff\xff" + data[16:],
            data[:100],
        )[at // TICK_MS % 3]
    return data


class Source:
    """An invented byte source that records when each byte was taken."""

    def __init__(self) -> None:
        self.decoder = Decoder()
        self._sent = 0
        self._offsets: list[int] = []
        self._times: list[int] = []

    def send(self, data: bytes, at: int) -> list[dict[str, object]]:
        """Decode in uneven pieces. Frames keep their own time, however late they are."""
        self._offsets.append(self._sent)
        self._times.append(at)
        self._sent += len(data)
        return self._frames(
            got for i in range(0, len(data), 37) for got in self.decoder.feed(data[i : i + 37])
        )

    def finish(self) -> list[dict[str, object]]:
        return self._frames(self.decoder.finish())

    def _frames(self, packets: Iterable[Packet]) -> list[dict[str, object]]:
        return [
            explorer_frame(p, self._times[bisect_right(self._offsets, p.offset) - 1], MOUNT)
            for p in packets
        ]


def _decoded(faults: bool) -> tuple[Delivery, ...]:
    """Hand each frame on at the moment its packet is released."""
    source = Source()
    out: list[Delivery] = []
    for at in range(0, END_MS + 1, TICK_MS):
        if faults and at == RESTART_MS:
            source.decoder.restart()  # The script knows that it reopened the source
        out += [(at + DELAY_MS, frame) for frame in source.send(_wire(at, faults), at)]
    return tuple(out)


ODS_SCENES = (
    Scene("ods", "Decoded packets",
          "The doorway walk, encoded as invented ODS packets, split into 37-byte pieces "
          "and decoded. Small offsets come from rounding in the packet format.",
          _decoded(faults=False)),
    Scene("ods-faults", "Damaged packets",
          "A repeat at 2 s and noise at 2.5 s do no harm. Packets from 4 s to 5.75 s are "
          "damaged, so the state becomes unknown. At 10 s the script reopens the source "
          "and says so, because packet numbers alone cannot prove a restart.",
          _decoded(faults=True)),
)  # fmt: skip
