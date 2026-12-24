"""Opt-in progressive Wyoming bridge. Only one paired satellite per process."""

import argparse
import asyncio
import copy
import json
import secrets
import time
from contextlib import suppress
from pathlib import Path

from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioChunkConverter, AudioStart, AudioStop
from wyoming.error import Error
from wyoming.event import Event, async_read_event, async_write_event
from wyoming.handle import Handled
from wyoming.info import Describe
from wyoming.tts import (
    Synthesize,
    SynthesizeChunk,
    SynthesizeStart,
    SynthesizeStop,
    SynthesizeStopped,
)

if __package__:
    from .live_session import RealtimeSession, context_rooms, generate, upload
    from .live_tools import Tools, server_context
    from .music_catalog import Catalog
    from .realtime import CUE, Bridge, info
else:
    from live_session import RealtimeSession, context_rooms, generate, upload
    from live_tools import Tools, server_context
    from music_catalog import Catalog
    from realtime import CUE, Bridge, info

LIVE_INFO = copy.deepcopy(info)
LIVE_INFO.tts[0].supports_synthesize_streaming = True
CAPTURE_LIMIT = 16000 * 2 * 20
CLAIM_TIMEOUT = 8
PROVIDER_TIMEOUT = 18


class Turn:
    """Per-request, in-memory queues. Only timing offsets leave this object."""

    def __init__(self, sequence: int, early: bool, enabled: bool):
        self.sequence = sequence
        self.early = early
        self.enabled = enabled
        self.input_ref = "turn" + secrets.token_hex(16)
        self.reply_ref = "reply" + secrets.token_hex(16)
        self.paired = asyncio.Event()
        self.claimed = False
        self.ended = False
        self.start = time.monotonic()
        self.times: dict[str, float] = {}
        self.reused = False
        self.failure: str | None = None
        self.incoming: asyncio.Queue[bytes | None] = asyncio.Queue(2200)
        self.outgoing: asyncio.Queue[bytes | None] = asyncio.Queue(128)
        self.worker: asyncio.Task | None = None
        self.expiry: asyncio.TimerHandle | None = None
        self.result = False
        self.tools: Tools | None = None
        self.listen_again = False
        self.finished = asyncio.Event()

    def mark(self, name: str) -> None:
        self.times.setdefault(name, time.monotonic())

    async def frames(self):
        while (frame := await self.incoming.get()) is not None:
            yield frame

    def report(self, result: str) -> None:
        if self.result:
            return
        self.result = True
        if not self.enabled:
            return
        zero = self.times.get("input_end", self.start)
        print(
            json.dumps(
                dict(
                    type="bridge_timing",
                    sequence=self.sequence,
                    result=result,
                    path="stream" if self.early else "paired_buffer",
                    reused=self.reused,
                    failure=self.failure,
                    ms={k: round(1000 * (v - zero), 2) for k, v in self.times.items()},
                )
            ),
            flush=True,
        )


class LiveBridge(Bridge):
    def __init__(self, cfg, key):
        super().__init__(cfg, key)
        if not all(
            isinstance(cfg.get(i), str) and cfg[i]
            for i in ("device", "satellite", "ha")
        ):
            raise ValueError("Need one device, satellite and HA host")
        self.provider = RealtimeSession(key, cfg.get("idle_seconds", 600))
        self.approved = context_rooms(cfg)
        self.tls = server_context(cfg["paired_tls"]) if cfg.get("paired_tls") else None
        self.catalog = (
            Catalog(key, cfg["catalog_model"]) if cfg.get("catalog_model") else None
        )
        self.current: Turn | None = None
        self.jobs: set[asyncio.Task] = set()

    def verified(self, ctx) -> bool:
        return (
            isinstance(ctx, dict)
            and ctx.get("device_id") == self.cfg["device"]
            and ctx.get("satellite_id") == self.cfg["satellite"]
        )

    def finish(self, turn: Turn, result: str) -> None:
        if self.current is not turn:
            return
        self.current = None
        turn.finished.set()
        if turn.expiry:
            turn.expiry.cancel()
        if turn.worker and not turn.worker.done():
            turn.worker.cancel()
        # Wake a consumer waiting on a cancelled producer and drop queued PCM.
        if result == "interrupted":
            while not turn.outgoing.empty():
                turn.outgoing.get_nowait()
            turn.outgoing.put_nowait(None)
        if result != "answer_written" and turn.worker:
            self.provider.discard(
                cancel=turn.paired.is_set() and "validated" not in turn.times
            )
        turn.report(result)

    def expire_after(self, turn: Turn, reason: str) -> None:
        if turn.expiry:
            turn.expiry.cancel()
        turn.expiry = asyncio.get_running_loop().call_later(
            CLAIM_TIMEOUT, self.finish, turn, reason
        )

    async def close(self):
        if self.current:
            self.finish(self.current, "aborted")
        if self.jobs:
            await asyncio.gather(*tuple(self.jobs), return_exceptions=True)
        await self.provider.close()

    def begin(self, early: bool) -> Turn:
        if self.current and early and self.current.claimed:
            self.finish(self.current, "interrupted")
        if self.current is not None:
            raise ValueError("busy")
        now = time.monotonic()
        self.calls = [t for t in self.calls if now - t < 3600]
        self.sequence += 1
        self.current = turn = Turn(
            self.sequence, early, self.cfg.get("stage_timings") is True
        )
        if len(self.calls) >= 30:
            turn.failure = "limited"
        return turn

    def start(self, turn: Turn) -> None:
        if turn.worker is not None or turn.failure:
            return
        self.calls.append(time.monotonic())
        turn.worker = task = asyncio.create_task(self.produce(turn))
        self.jobs.add(task)
        task.add_done_callback(self.jobs.discard)

    async def produce(self, turn: Turn) -> None:
        try:
            async with asyncio.timeout(32):
                ws, turn.reused = await self.provider.borrow()
                turn.mark("session_ready")
                await upload(ws, turn.frames(), turn.mark)
                await turn.paired.wait()
            async with asyncio.timeout(PROVIDER_TIMEOUT):
                await generate(
                    ws,
                    self.rooms,
                    turn.outgoing.put,
                    turn.mark,
                    approved=self.approved,
                    tools=turn.tools,
                )
            self.provider.release()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Never print provider text, requests, audio or credentials.
            turn.failure = type(exc).__name__
            turn.mark("failed")
            if self.current is turn:
                self.provider.discard(cancel=turn.paired.is_set())
        await turn.outgoing.put(None)

    async def listen(
        self, transcribe: Transcribe, reader, writer, secure=False
    ) -> None:
        # Legacy STT has no device identity. Keep those frames local until
        # the conversation service verifies both IDs. Reject a mismatched claim.
        if transcribe.context is not None and not self.verified(transcribe.context):
            raise ValueError("wrong microphone")
        early = self.verified(transcribe.context)
        if secure and not early or self.tls and not secure:
            raise ValueError("paired transport required")
        turn = self.begin(early)
        try:
            if secure:
                ctx = transcribe.context
                depth = ctx.get("depth")
                if type(depth) is not int or not 0 <= depth <= 2:
                    raise ValueError("invalid continuation")
                if depth:
                    turn.mark("followup")
                turn.listen_again = (
                    ctx.get("can_listen") is True
                    and self.cfg.get("followups") is True
                    and depth < 2
                    and not turn.failure
                )
                playback = (
                    ctx.get("playback") is True and self.cfg.get("playback") is True
                )
                native = (
                    ctx.get("native_assist") is True
                    and self.cfg.get("native_assist") is True
                )
                turn.tools = Tools(
                    reader, writer, turn, playback, self.catalog, native=native
                )
            converter = AudioChunkConverter(rate=24000, width=2, channels=1)
            size = 0
            started = False
            async with asyncio.timeout(24) as deadline:
                while (ev := await async_read_event(reader)) is not None:
                    if AudioStart.is_type(ev.type) and not started:
                        fmt = AudioStart.from_event(ev)
                        if (fmt.rate, fmt.width, fmt.channels) != (16000, 2, 1):
                            raise ValueError("format")
                        started = True
                        continue
                    if not started:
                        raise ValueError("no start")
                    if AudioStop.is_type(ev.type):
                        if size < 3202:
                            raise ValueError("too short")
                        turn.mark("input_end")
                        turn.ended = True
                        turn.incoming.put_nowait(None)
                        self.expire_after(turn, "input_unclaimed")
                        context = (
                            {"listen_again": turn.listen_again} if secure else None
                        )
                        await async_write_event(
                            Transcript(turn.input_ref, context=context).event(), writer
                        )
                        if secure:
                            # Keep the adapter's private channel open for only this turn.
                            deadline.reschedule(asyncio.get_running_loop().time() + 27)
                            await turn.finished.wait()
                        return
                    if not AudioChunk.is_type(ev.type):
                        raise ValueError("missing stop")
                    chunk = AudioChunk.from_event(ev)
                    size += len(chunk.audio)
                    if (
                        (chunk.rate, chunk.width, chunk.channels) != (16000, 2, 1)
                        or size > CAPTURE_LIMIT
                        or len(chunk.audio) % 2
                    ):
                        raise ValueError("bad audio")
                    if chunk.audio:
                        turn.mark("first_input")
                        frame = converter.convert(chunk).audio
                        if frame:
                            turn.incoming.put_nowait(frame)
                            if early:
                                self.start(turn)
                raise EOFError
        except BaseException:
            self.finish(turn, "input_aborted")
            raise

    async def pair(self, request: Transcript, writer):
        turn = self.current
        if (
            turn is None
            or not turn.ended
            or turn.paired.is_set()
            or request.text != turn.input_ref
            or not self.verified(request.context)
        ):
            if (
                turn
                and turn.ended
                and request.text == turn.input_ref
                and not turn.paired.is_set()
            ):
                self.finish(turn, "denied")
            raise ValueError("unpaired")
        turn.mark("paired")
        turn.paired.set()
        self.start(turn)
        self.expire_after(turn, "reply_unclaimed")
        # Give HA a one-use stream reference immediately, even before delta 1.
        await async_write_event(
            Handled(
                text=turn.reply_ref,
                continue_conversation=turn.listen_again and not turn.failure,
            ).event(),
            writer,
        )
        turn.mark("reply_ready")

    async def play(self, token: str, streaming: bool, reader, writer) -> None:
        turn = self.current
        if (
            turn is None
            or not turn.paired.is_set()
            or turn.claimed
            or token != turn.reply_ref
        ):
            raise ValueError("unknown reply")
        turn.claimed = True
        if turn.expiry:
            turn.expiry.cancel()
        turn.mark("synthesis")
        disconnected = asyncio.create_task(reader.read(1))
        result = "aborted"
        try:
            await async_write_event(AudioStart(24000, 2, 1).event(), writer)
            sent = False
            while turn.worker is not None:
                next_frame = asyncio.create_task(turn.outgoing.get())
                try:
                    await asyncio.wait(
                        (next_frame, disconnected), return_when=asyncio.FIRST_COMPLETED
                    )
                    if disconnected.done():
                        raise EOFError
                    audio = next_frame.result()
                finally:
                    if not next_frame.done():
                        next_frame.cancel()
                if audio is None or self.current is not turn:
                    break
                for i in range(0, len(audio), 8192):
                    if self.current is not turn:
                        break
                    await async_write_event(
                        AudioChunk(24000, 2, 1, audio[i : i + 8192]).event(), writer
                    )
                    turn.mark("first_write")
                    sent = True
            if self.current is not turn:
                result = "interrupted"
            elif turn.failure or not sent:
                await async_write_event(AudioChunk(24000, 2, 1, CUE).event(), writer)
                result = "partial_with_cue" if sent else "cue_written"
            else:
                result = "answer_written"
            await async_write_event(AudioStop().event(), writer)
            if streaming:
                await async_write_event(SynthesizeStopped().event(), writer)
            turn.mark("last_write")
        except BaseException:
            result = "aborted"
            raise
        finally:
            disconnected.cancel()
            self.finish(turn, result)

    async def handle(self, reader, writer):
        try:
            if writer.get_extra_info("peername")[0] != self.cfg["ha"]:
                return
            async with asyncio.timeout(55):
                ev = await async_read_event(reader)
                if ev is None:
                    return
                if ev.type == "paired-tls" and self.tls:
                    await async_write_event(Event(type="paired-ready"), writer)
                    await writer.start_tls(self.tls, ssl_handshake_timeout=3)
                    request = await async_read_event(reader)
                    if not request or not Transcribe.is_type(request.type):
                        raise ValueError("expected paired audio")
                    await self.listen(
                        Transcribe.from_event(request), reader, writer, secure=True
                    )
                elif Describe.is_type(ev.type):
                    await async_write_event(LIVE_INFO.event(), writer)
                elif Transcribe.is_type(ev.type):
                    await self.listen(Transcribe.from_event(ev), reader, writer)
                elif Transcript.is_type(ev.type):
                    await self.pair(Transcript.from_event(ev), writer)
                elif Synthesize.is_type(ev.type):
                    await self.play(
                        Synthesize.from_event(ev).text.strip(), False, reader, writer
                    )
                elif SynthesizeStart.is_type(ev.type):
                    parts = ""
                    token = None
                    async with asyncio.timeout(4):
                        while (msg := await async_read_event(reader)) is not None:
                            if SynthesizeChunk.is_type(msg.type):
                                parts += SynthesizeChunk.from_event(msg).text
                                if len(parts) > 100:
                                    raise ValueError("oversized reply")
                            elif Synthesize.is_type(msg.type) and token is None:
                                token = Synthesize.from_event(msg).text
                            elif SynthesizeStop.is_type(msg.type):
                                if parts and (token is None or token == parts):
                                    break
                                raise ValueError("mismatched reply")
                            else:
                                raise ValueError("invalid synthesis event")
                        else:
                            raise EOFError
                    await self.play(parts.strip(), True, reader, writer)
                else:
                    raise ValueError("unknown operation")
        except Exception as exc:
            print("bridge", type(exc).__name__, flush=True)
            with suppress(Exception):
                await async_write_event(
                    Error(text="Voice unavailable", code="unavailable").event(), writer
                )
        finally:
            writer.close()


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("config")
    cfg = json.loads(Path(parser.parse_args().config).read_text())
    if cfg.get("streaming") is not True:
        raise ValueError("Explicit streaming opt-in required")
    key = Path(".env.local").read_text().strip().split("=", 1)[1].strip('"')
    bridge = LiveBridge(cfg, key)
    server = await asyncio.start_server(bridge.handle, cfg["bind"], cfg["port"])
    try:
        async with server:
            print("ready", flush=True)
            await asyncio.gather(server.serve_forever(), bridge.refresh())
    finally:
        await bridge.close()


if __name__ == "__main__":
    asyncio.run(main())
