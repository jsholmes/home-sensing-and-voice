"""Single disposable decoder. Input only via stdin. Output only framed JPEGs."""

import io
import json
import struct
import sys
import time
from collections.abc import Iterator

import av
from PIL import Image

from .targets import animate, target

HEADER = struct.Struct(
    "!IIIdd"
)  # length, width, height, decode ms, packet ready (monotonic)
MAX_JPEG = 1_500_000


def jpeg(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=86)
    return buffer.getvalue()


def frames(key: str, url: str | None) -> Iterator[tuple[av.VideoFrame, float, float]]:
    if url is None:
        base = target(key)
        decoder = av.CodecContext.create("mjpeg", "r")
        while True:
            deadline = time.monotonic() + 1 / 12
            packet = av.Packet(jpeg(animate(base, time.monotonic())))
            start = time.monotonic()
            decoded = decoder.decode(packet)
            yield decoded[0], (time.monotonic() - start) * 1000, start
            time.sleep(max(0, deadline - time.monotonic()))
    else:
        options = {
            "rtsp_transport": "tcp",
            "allowed_media_types": "video",
            "protocol_whitelist": "rtsp,tcp",
        }
        with av.open(url, format="rtsp", options=options, timeout=(5, 3)) as source:
            for pkt in source.demux(source.streams.video[0]):
                start = time.monotonic()
                result = pkt.decode()
                elapsed = (time.monotonic() - start) * 1000
                for frame in result:
                    yield frame, elapsed, start


def main() -> None:
    av.logging.set_level(av.logging.PANIC)
    key, url = json.loads(sys.stdin.buffer.readline())
    last = -1.0
    for frame, ms, ready in frames(key, url):
        data = b""
        if time.monotonic() - last >= 0.15:
            width = min(frame.width, 960)
            height = max(1, round(frame.height * width / frame.width))
            if height > 1200:
                raise ValueError("unsupported aspect ratio")
            data = jpeg(
                frame.reformat(width=width, height=height, format="rgb24").to_image()
            )
            if len(data) > MAX_JPEG:
                raise ValueError("preview too large")
            last = time.monotonic()
        sys.stdout.buffer.write(
            HEADER.pack(len(data), frame.width, frame.height, ms, ready) + data
        )
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
