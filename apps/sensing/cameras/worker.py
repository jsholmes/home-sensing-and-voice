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
from .transport import AUTH_FAILED, pinned_stream

HEADER = struct.Struct(
    "!IIIIIddd"
)  # JPEG length, width, height, frame count, packet bytes, decode ms, ready, PTS
MAX_JPEG = 1_500_000


def jpeg(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=86)
    return buffer.getvalue()


def batches(
    key: str, url: str | None
) -> Iterator[tuple[list[av.VideoFrame], int, float, float]]:
    """One sample per decode call, including buffered packets with no output."""
    if url is None:
        base = target(key)
        decoder = av.CodecContext.create("mjpeg", "r")
        while True:
            deadline = time.monotonic() + 1 / 12
            packet = av.Packet(jpeg(animate(base, time.monotonic())))
            start = time.monotonic()
            decoded = decoder.decode(packet)
            yield decoded, packet.size, (time.monotonic() - start) * 1000, start
            time.sleep(max(0, deadline - time.monotonic()))
    else:
        endpoint, nonce = pinned_stream(key, url)
        options = {
            "user_agent": nonce,
            "rtsp_transport": "tcp",
            "allowed_media_types": "video",
            "protocol_whitelist": "rtsp,tcp",
            "codec_whitelist": "h264",
        }
        with av.open(
            endpoint, format="rtsp", options=options, timeout=(5, 3)
        ) as source:
            video = source.streams.video[0]
            if video.codec_context.name != "h264":
                raise ValueError("unsupported video")
            for pkt in source.demux(video):
                if not pkt.size:  # Skip the flush sentinel at end of stream.
                    break
                start = time.monotonic()
                result = pkt.decode()
                elapsed = (time.monotonic() - start) * 1000
                yield result, pkt.size, elapsed, start


def main() -> None:
    av.logging.set_level(av.logging.PANIC)
    key, url = json.loads(sys.stdin.buffer.readline())
    if url is not None and sys.argv[1:] != ["--allow-live-video"]:
        raise ValueError("missing opt-in")
    last = -1.0
    for decoded, size, ms, ready in batches(key, url):
        frame = decoded[-1] if decoded else None
        pts = frame.time if frame is not None else None
        data = b""
        if frame is not None and time.monotonic() - last >= 0.15:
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
            HEADER.pack(
                len(data),
                frame.width if frame else 0,
                frame.height if frame else 0,
                len(decoded),
                size,
                ms,
                ready,
                pts if pts is not None else float("nan"),
            )
            + data
        )
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    try:
        main()
    except (av.error.HTTPUnauthorizedError, av.error.HTTPForbiddenError):
        sys.exit(AUTH_FAILED)
    except Exception:  # noqa: BLE001
        # Do not let FFmpeg exceptions containing input URLs escape.
        sys.exit(1)
