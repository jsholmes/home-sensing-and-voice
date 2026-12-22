"""Compare buffered, preconnected and direct synthetic PCM over local test peers."""

import argparse
import asyncio
import base64
import json
import time
from collections.abc import AsyncIterator
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from benchmark import exchange as wyoming
from benchmark import server_rows, spread
from realtime import Bridge
from turn import exchange
from voice_trace import parse
from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioChunkConverter, AudioStart, AudioStop
from wyoming.client import AsyncTcpClient
from wyoming.handle import Handled
from wyoming.tts import Synthesize

HOST = "127.0.0.1"


class Peer:
    """Synthetic WebSocket peer. No credentials, sound device or network transport."""

    def __init__(self, number: int, *, delay: float = 0.020):
        self.delay = delay
        self.frames = [bytes([number, n]) * 480 for n in range(1, 5)]
        self.sent: list[str] = []
        self.marks: dict[str, float] = {}
        self.first = asyncio.Event()
        self.received = 0
        self.closed = False

    def mark(self, event: str, t: float | None = None) -> None:
        self.marks.setdefault(event, time.monotonic() * 1000 if t is None else t)

    async def __aenter__(self):
        await asyncio.sleep(self.delay * 2)
        return self

    async def __aexit__(self, *_):
        self.closed = True

    async def send(self, data: str) -> None:
        event = json.loads(data)
        self.sent.append(event["type"])
        if event["type"] == "input_audio_buffer.append":
            self.received += len(base64.b64decode(event["audio"], validate=True))
        if event["type"] == "response.cancel":
            self.frames.clear()

    async def recv(self) -> str:
        if "session.update" not in self.sent:
            return '{"type":"session.created"}'
        if "response.create" not in self.sent:
            return '{"type":"session.updated"}'
        await asyncio.sleep(self.delay)
        if self.frames:
            self.mark("provider_first_audio")
            self.first.set()
            return json.dumps(
                {
                    "type": "response.output_audio.delta",
                    "delta": base64.b64encode(self.frames.pop(0)).decode(),
                }
            )
        self.mark("provider_done")
        return '{"type":"response.done","response":{"status":"completed"}}'


class Preview:
    """Single synthetic sink. Invalidate callbacks before cancelling a turn."""

    def __init__(self):
        self.pending = bytearray()
        self.active: asyncio.Task | None = None
        self.interrupted = False

    async def run(self, peer: Peer, frames: AsyncIterator[bytes]) -> None:
        if self.active is not None:
            raise RuntimeError("busy")
        self.pending.clear()
        task = asyncio.current_task()
        self.active = task
        self.interrupted = False

        def emit(data: bytes):
            if self.active is task and not self.interrupted:
                peer.mark("first_chunk")
                self.pending.extend(data)

        finished = False
        try:
            async with asyncio.timeout(5), peer:
                await peer.send('{"type":"session.update"}')
                await peer.recv()
                pcm = await exchange(peer, frames, {}, preview=emit)
                if pcm != self.pending:
                    raise ValueError("mismatched audio")
            finished = True
        finally:
            if not finished or self.interrupted:
                self.pending.clear()
            self.active = None

    async def interrupt(self) -> None:
        self.pending.clear()
        task = self.active
        if task is not None:
            self.interrupted = True
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def microphone(
    peer: Peer, start: float | None = None
) -> AsyncIterator[AudioChunk]:
    # Six 20 ms packets. Only relative timing on this event loop matters.
    if start is None:
        start = time.monotonic()
    for i in range(6):
        await asyncio.sleep(max(0, start + 0.02 * i - time.monotonic()))
        yield AudioChunk(16000, 2, 1, b"\x01\x00" * 320)
    await asyncio.sleep(max(0, start + 0.12 - time.monotonic()))
    peer.mark("input_end")


async def direct(peer: Peer) -> bytes:
    start = time.monotonic()
    converter = AudioChunkConverter(rate=24000, width=2, channels=1)

    async def frames():
        async for chunk in microphone(peer, start):
            yield converter.convert(chunk).audio

    preview = Preview()
    await preview.run(peer, frames())
    return bytes(preview.pending)


async def stock(peer: Peer, port: int) -> bytes:
    with patch("realtime.connect", return_value=peer):
        async with AsyncTcpClient(HOST, port, read_timeout=3) as client:
            await client.write_event(Transcribe(language="en").event())
            await client.write_event(AudioStart(16000, 2, 1).event())
            async for chunk in microphone(peer):
                await client.write_event(chunk.event())
            await client.write_event(AudioStop().event())
            question = Transcript.from_event(await client.read_event()).text
        result = await wyoming(
            HOST, port, Transcript(question, context={"device_id": "demo"})
        )
        reply = Handled.from_event(result[-1][1]).text
        played = await wyoming(HOST, port, Synthesize(text=reply))
        chunks = [
            (t, AudioChunk.from_event(e).audio)
            for t, e in played
            if AudioChunk.is_type(e.type)
        ]
        if not chunks:
            raise ValueError("no playback")
        peer.mark("first_chunk", chunks[0][0])
        return b"".join(chunk for _, chunk in chunks)


async def trial(mode: str, attempts: int, *, stages: bool = False) -> str:
    if mode not in ("buffered", "preconnect", "stream") or not 1 <= attempts <= 30:
        raise ValueError("expected a supported mode and 1..30 attempts")
    records = [
        {
            "type": "run",
            "schema": 1,
            "evidence": "loopback",
            "attempts": attempts,
            "versions": {
                "satellite": "none",
                "firmware": "none",
                "bridge": mode + "-v1",
                "provider": "fake",
                "model": "40ms-open-20ms-chunk",
            },
            "clocks": {"host": {"layer": "server", "uncertainty_ms": 1}},
        }
    ]
    bridge = Bridge(
        {
            "ha": HOST,
            "device": "demo",
            "preconnect": mode == "preconnect",
            "stage_timings": stages,
        },
        "dummy",
    )
    server = (
        await asyncio.start_server(bridge.handle, HOST, 0) if mode != "stream" else None
    )
    try:
        for i in range(1, attempts + 1):
            turn = f"t{i:02d}"
            records.append(
                {
                    "type": "turn",
                    "turn": turn,
                    "start": "cold" if i == 1 else "warm",
                    "expects": ["answer"],
                }
            )
            peer = Peer(i)
            expected = b"".join(peer.frames)
            reason = None
            try:
                async with asyncio.timeout(5):
                    audio = (
                        await stock(peer, server.sockets[0].getsockname()[1])
                        if server
                        else await direct(peer)
                    )
                if audio != expected or not peer.closed or not peer.received:
                    reason = "wrong_answer"
            except TimeoutError:
                reason = "timeout"
            except (
                OSError,
                EOFError,
                ValueError,
                KeyError,
                IndexError,
                TypeError,
                AttributeError,
            ):
                reason = "other"
            for key, t in sorted(peer.marks.items(), key=lambda kv: kv[1]):
                records.append(
                    {
                        "type": "event",
                        "turn": turn,
                        "event": key,
                        "clock": "host",
                        "t_ms": round(t, 3),
                    }
                )
            if reason:
                records.append(
                    {
                        "type": "outcome",
                        "turn": turn,
                        "status": "failed",
                        "reason": reason,
                    }
                )
            else:
                records.append({"type": "outcome", "turn": turn, "status": "ok"})
    finally:
        if server is not None:
            server.close()
            await server.wait_closed()
        await bridge.close()
    return "".join(json.dumps(row) + "\n" for row in records)


async def interruption_times(attempts: int) -> list[float]:
    """Time a local stop after the first delta. No acoustic or WAN claim."""
    durations = []
    player = Preview()

    async def ready():
        yield bytes(5760)

    for i in range(attempts):
        peer = Peer(i + 1)
        async with asyncio.TaskGroup() as tasks:
            task = tasks.create_task(player.run(peer, ready()))
            await asyncio.wait_for(peer.first.wait(), 2)
            if not player.pending:
                raise RuntimeError("no preview before interrupt")
            started = time.monotonic()
            await player.interrupt()
            durations.append((time.monotonic() - started) * 1000)
            if (
                not task.cancelled()
                or not peer.closed
                or player.pending
                or peer.frames
                or peer.sent.count("response.cancel") != 1
            ):
                raise RuntimeError("interruption failed")
    return durations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--stream", action="store_true", help="Include the synthetic direct preview"
    )
    parser.add_argument("--attempts", type=int, default=12)
    parser.add_argument(
        "--stages",
        action="store_true",
        help="Print bridge stage timings for the two Wyoming paths",
    )
    args = parser.parse_args()
    modes = ["buffered", "preconnect"]
    if args.stream:
        modes.append("stream")
    for mode in modes:
        with redirect_stdout(StringIO()) as output:
            data = asyncio.run(trial(mode, args.attempts, stages=args.stages))
        result = parse(data)
        path = Path("artifacts") / ("trial-" + mode + ".jsonl")
        path.parent.mkdir(exist_ok=True)
        path.write_text(data, encoding="utf-8")
        print(mode, "· local synthetic bytes only ·", path)
        if args.stages:
            for line in output.getvalue().splitlines():
                if line.startswith('{"type": "bridge_timing"'):
                    print(line)
        print("Interval | Start | Attempts | Failed | Observed | Median ms | p95 ms")
        for row in server_rows(result):
            print(" | ".join(map(str, row)))

    if args.stream:
        timings = asyncio.run(interruption_times(args.attempts))
        print("Local interruption to empty queue and closed fake peer (ms)")
        print("Attempts | Median | p95")
        print(" | ".join([str(len(timings)), *spread(timings)]))


if __name__ == "__main__":
    main()
