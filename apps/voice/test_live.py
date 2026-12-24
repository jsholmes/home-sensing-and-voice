"""Offline protocol checks. Do not connect to a provider or read a real microphone."""

import asyncio
import base64
import contextlib
import io
import json
import unittest
from unittest.mock import patch

from live import CUE, LiveBridge
from websockets.protocol import State
from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.client import AsyncTcpClient
from wyoming.error import Error
from wyoming.handle import Handled
from wyoming.info import Describe, Info
from wyoming.tts import (
    Synthesize,
    SynthesizeChunk,
    SynthesizeStart,
    SynthesizeStop,
    SynthesizeStopped,
)

CTX = {"device_id": "test-device", "satellite_id": "assist_satellite.example"}
PCM = b"\x02\x00" * 2400


class Provider:
    state = State.OPEN

    def __init__(self):
        self.sent = []
        self.queue = asyncio.Queue()
        self.upload = asyncio.Event()
        self.answer = asyncio.Event()
        self.closed = asyncio.Event()
        self.hold_close = asyncio.Event()
        self.hold_close.set()

    async def send(self, raw):
        obj = json.loads(raw)
        self.sent.append(obj)
        if obj["type"] == "input_audio_buffer.append":
            self.upload.set()
        if obj["type"] == "response.create":
            self.answer.set()

    async def recv(self):
        return json.dumps(await self.queue.get())

    def delta(self):
        self.queue.put_nowait(
            dict(
                type="response.output_audio.delta", delta=base64.b64encode(PCM).decode()
            )
        )

    def done(self, calls=(), status="completed"):
        self.queue.put_nowait(
            dict(type="response.done", response={"status": status, "output": calls})
        )


class LiveTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.peers = []
        self.log = self.enterContext(contextlib.redirect_stdout(io.StringIO()))

        @contextlib.asynccontextmanager
        async def session(key, *, live_options):
            self.assertEqual(live_options["reasoning"]["effort"], "minimal")
            peer = Provider()
            self.peers.append(peer)
            try:
                yield peer
            finally:
                await peer.hold_close.wait()
                peer.closed.set()

        self.enterContext(patch("live_session.session", session))
        self.bridge = LiveBridge(
            dict(
                ha="127.0.0.1",
                device=CTX["device_id"],
                satellite=CTX["satellite_id"],
                stage_timings=True,
            ),
            "unused",
        )
        self.addAsyncCleanup(self.bridge.close)
        server = await asyncio.start_server(self.bridge.handle, "127.0.0.1", 0)
        await self.enterAsyncContext(server)
        self.port = server.sockets[0].getsockname()[1]

    def client(self):
        return AsyncTcpClient("127.0.0.1", self.port, read_timeout=1)

    async def capture(self, ctx=CTX, before_stop=None):
        async with self.client() as c:
            for item in (
                Transcribe(language="en", context=ctx),
                AudioStart(16000, 2, 1),
                AudioChunk(16000, 2, 1, PCM),
            ):
                await c.write_event(item.event())
            if before_stop:
                await before_stop()
            await c.write_event(AudioStop().event())
            ev = await c.read_event()
            self.assertTrue(Transcript.is_type(ev.type))
            return Transcript.from_event(ev).text

    async def pair(self, ref, ctx=CTX):
        async with self.client() as c:
            await c.write_event(Transcript(ref, context=ctx).event())
            e = await c.read_event()
            if Error.is_type(e.type):
                return None
            return Handled.from_event(e).text

    @contextlib.asynccontextmanager
    async def play(self, token, stream=True):
        async with self.client() as c:
            events = [Synthesize(text=token)]
            if stream:
                events = [
                    SynthesizeStart(),
                    SynthesizeChunk(text=token[:4]),
                    SynthesizeChunk(text=token[4:]),
                    *events,
                    SynthesizeStop(),
                ]
            for s in events:
                await c.write_event(s.event())
            self.assertTrue(AudioStart.is_type((await c.read_event()).type))
            yield c

    async def read(self, token, stream=True):
        async with self.play(token, stream) as c:
            out = bytearray()
            while True:
                ev = await c.read_event()
                if AudioStop.is_type(ev.type):
                    break
                out.extend(AudioChunk.from_event(ev).audio)
            if stream:
                self.assertTrue(SynthesizeStopped.is_type((await c.read_event()).type))
            return bytes(out)

    async def test_bidirectional_early_delivery_and_reuse(self):
        async with self.client() as c:
            await c.write_event(Describe().event())
            self.assertTrue(
                Info.from_event(await c.read_event())
                .tts[0]
                .supports_synthesize_streaming
            )

        async def first():
            async with asyncio.timeout(1):
                while not self.peers:
                    await asyncio.sleep(0.001)
                await self.peers[0].upload.wait()
            self.assertFalse(self.peers[0].answer.is_set())

        ref = await self.capture(before_stop=first)
        p = self.peers[0]
        self.assertNotIn("input_audio_buffer.commit", [i["type"] for i in p.sent])
        with patch("live_session.spoken_clock", return_value="seven oh eight"):
            reply = await self.pair(ref)
            await asyncio.wait_for(p.answer.wait(), 1)
        self.assertIn("seven oh eight", p.sent[-1]["response"]["instructions"])
        p.delta()
        async with self.play(reply) as c:
            first_packet = await c.read_event()
            self.assertEqual(AudioChunk.from_event(first_packet).audio, PCM)
            self.assertNotIn("validated", self.bridge.current.times)
            p.delta()
            p.done()
            self.assertEqual(AudioChunk.from_event(await c.read_event()).audio, PCM)
            self.assertTrue(AudioStop.is_type((await c.read_event()).type))
            self.assertTrue(SynthesizeStopped.is_type((await c.read_event()).type))
        self.assertFalse(p.closed.is_set())
        p.answer.clear()
        with patch("live_session.spoken_clock", return_value="seven oh nine"):
            reply = await self.pair(await self.capture())
            await asyncio.wait_for(p.answer.wait(), 1)
        self.assertEqual(len(self.peers), 1)
        self.assertTrue(self.bridge.current.reused)
        self.assertIn("seven oh nine", p.sent[-1]["response"]["instructions"])
        p.delta()
        p.done()
        self.assertEqual(await self.read(reply, False), PCM)
        self.assertNotIn(CTX["device_id"], self.log.getvalue())
        self.assertNotIn(reply, self.log.getvalue())
        self.assertNotIn("seven oh nine", self.log.getvalue())

    async def test_quiet_speech_raised_before_last_delta_and_cue_unchanged(self):
        configured = LiveBridge(dict(self.bridge.cfg, voice_gain_db=14), "unused")
        self.addAsyncCleanup(configured.close)
        self.bridge.voice_gain_db = configured.voice_gain_db
        token = await self.pair(await self.capture())
        p = self.peers[-1]
        await asyncio.wait_for(p.answer.wait(), 1)
        p.delta()
        async with self.play(token) as c:
            first = AudioChunk.from_event(await c.read_event())
            self.assertEqual(first.audio[:2], b"\x0a\x00")
            self.assertNotIn("validated", self.bridge.current.times)
            p.done(status="failed")
            tail = bytearray()
            while True:
                event = await c.read_event()
                if AudioStop.is_type(event.type):
                    break
                tail.extend(AudioChunk.from_event(event).audio)
            self.assertEqual(first.audio + tail, b"\x0a\x00" * 2400 + CUE)
        for gain in (True, "14", -1, float("nan"), float("inf"), 19):
            with self.assertRaises(ValueError):
                LiveBridge(dict(self.bridge.cfg, voice_gain_db=gain), "unused")

    async def test_level_after_varispeed_on_whole_and_streaming_answers(self):
        self.bridge.voice_rate = 0.93
        self.bridge.voice_gain_db = 18
        for streaming in (False, True):
            token = await self.pair(await self.capture())
            peer = self.peers[-1]
            await asyncio.wait_for(peer.answer.wait(), 1)
            peer.answer.clear()
            peer.delta()
            peer.delta()
            peer.done()
            audio = await self.read(token, streaming)
            self.assertLess(abs(len(audio) / 2 - 4800 / 0.93), 2)
            self.assertEqual(audio, b"\x10\x00" * (len(audio) // 2))

    async def test_voice_rate_streams_continuously_and_resets_between_answers(self):
        configured = LiveBridge(dict(self.bridge.cfg, voice_rate=0.93), "unused")
        self.addAsyncCleanup(configured.close)
        self.bridge.voice_rate = configured.voice_rate
        for _ in range(2):
            ref = await self.capture()
            token = await self.pair(ref)
            p = self.peers[-1]
            await asyncio.wait_for(p.answer.wait(), 1)
            p.answer.clear()
            p.delta()
            async with self.play(token) as c:
                first = AudioChunk.from_event(await c.read_event())
                self.assertEqual(
                    (first.rate, first.width, first.channels), (24000, 2, 1)
                )
                self.assertGreater(len(first.audio), len(PCM))
                self.assertNotIn("validated", self.bridge.current.times)
                p.delta()
                p.done()
                second = AudioChunk.from_event(await c.read_event())
                full = first.audio + second.audio
                self.assertLess(abs(len(full) / 2 - 4800 / 0.93), 2)
                self.assertEqual(full, b"\x02\x00" * (len(full) // 2))
                self.assertTrue(AudioStop.is_type((await c.read_event()).type))
                self.assertTrue(SynthesizeStopped.is_type((await c.read_event()).type))
        for rate in (False, "0.93", 0.0, float("nan"), 1.25):
            with self.assertRaises(ValueError):
                LiveBridge(dict(self.bridge.cfg, voice_rate=rate), "unused")

    async def test_missing_and_wrong_pairing(self):
        async with self.client() as c:
            await c.write_event(
                Transcribe(context=dict(CTX, satellite_id="other")).event()
            )
            self.assertTrue(Error.is_type((await c.read_event()).type))
        ref = await self.capture(ctx=None)
        self.assertFalse(self.peers)
        self.assertIsNone(await self.pair(ref, dict(CTX, device_id="other")))
        self.assertFalse(self.peers)
        ref = await self.capture()
        p = self.peers[-1]
        self.assertIsNone(await self.pair(ref, dict(CTX, device_id="other")))
        self.assertFalse(p.answer.is_set())
        await asyncio.wait_for(p.closed.wait(), 1)
        self.assertIsNone(await self.pair(ref))

    async def test_slow_lookup_cannot_arm_playback_until_audio(self):
        self.bridge.cfg["defer_playback"] = True
        ref = await self.capture()
        p = self.peers[0]
        async with AsyncTcpClient("127.0.0.1", self.port, read_timeout=5) as c:
            await c.write_event(Transcript(ref, context=CTX).event())
            reply = asyncio.create_task(c.read_event())
            await asyncio.wait_for(p.answer.wait(), 1)
            p.done(
                [
                    dict(
                        type="function_call",
                        call_id="lookup",
                        status="completed",
                        name="lookup_fact",
                        arguments='{"kind":"temperature","room":"Fixture C"}',
                    )
                ]
            )
            await asyncio.sleep(2.1)
            self.assertFalse(
                reply.done(), "playback advertised while lookup response pending"
            )
            p.delta()
            token = Handled.from_event(await asyncio.wait_for(reply, 0.4)).text
            async with self.play(token) as sink:
                self.assertEqual(
                    AudioChunk.from_event(await sink.read_event()).audio, PCM
                )
                self.assertNotIn("validated", self.bridge.current.times)
                p.done()
                self.assertTrue(AudioStop.is_type((await sink.read_event()).type))

    async def test_only_current_data_on_verified_turns_no_extra_tool_pass(self):
        import time

        self.bridge.approved = ("Fixture A",)
        self.bridge.rooms = {
            "Fixture A": {"t": time.time(), "v": 71.5},
            "Fixture B": {"t": time.time(), "v": 80},
        }
        ref = await self.capture()
        p = self.peers[0]
        self.assertNotIn("Fixture A", str(p.sent))
        token = await self.pair(ref)
        await asyncio.wait_for(p.answer.wait(), 1)
        response = p.sent[-1]["response"]
        self.assertEqual(response["tool_choice"], "none")
        self.assertEqual(
            json.loads(response["instructions"].splitlines()[-1]), {"Fixture A": 71.5}
        )
        self.assertNotIn("Fixture B", str(p.sent))
        p.delta()
        p.done()
        self.assertEqual(await self.read(token), PCM)
        self.bridge.rooms["Fixture A"]["connected"] = False
        p.answer.clear()
        second = await self.pair(await self.capture())
        await asyncio.wait_for(p.answer.wait(), 1)
        self.assertEqual(len(self.peers), 1)
        self.assertEqual(
            json.loads(p.sent[-1]["response"]["instructions"].splitlines()[-1]), {}
        )
        p.done(
            [
                dict(
                    type="function_call",
                    name="lookup_fact",
                    status="completed",
                    call_id="bad",
                    arguments='{"room":"Fixture B","kind":"temperature"}',
                )
            ]
        )
        self.assertEqual(await self.read(second), CUE)
        self.assertNotIn("conversation.item.create", [e["type"] for e in p.sent])
        self.assertNotIn("instructions", self.log.getvalue())
        self.assertNotIn("Fixture A", self.log.getvalue())

    async def test_legacy_capture_stays_local_until_both_ids_verified(self):
        ref = await self.capture(ctx=None)
        self.assertFalse(self.peers)
        reply = await self.pair(ref)
        self.assertIsNone(await self.pair(ref))
        p = self.peers[0]
        p.delta()
        p.done()
        self.assertEqual(await self.read(reply), PCM)
        async with self.client() as c:
            await c.write_event(Synthesize(text=reply).event())
            self.assertTrue(Error.is_type((await c.read_event()).type))

    async def test_lookup_and_closed_connection_replacement(self):
        import time

        self.bridge.rooms = {
            "Fixture C": {"t": time.time(), "v": 68},
            "Fixture D": {"t": time.time(), "v": 75},
        }
        reply = await self.pair(await self.capture())
        p = self.peers[0]
        p.queue.put_nowait(
            dict(type="response.output_item.added", item=dict(type="function_call"))
        )
        p.delta()
        p.done(
            [
                dict(
                    type="function_call",
                    name="lookup_fact",
                    call_id="a1",
                    status="completed",
                    arguments='{"kind":"temperature","room":"Fixture C"}',
                )
            ]
        )
        p.delta()
        p.done()
        self.assertEqual(await self.read(reply), PCM)
        item = next(i for i in p.sent if i["type"] == "conversation.item.create")[
            "item"
        ]
        self.assertEqual(
            json.loads(item["output"]), {"status": "ok", "value": 68, "units": "F"}
        )
        self.assertNotIn("Fixture D", str(p.sent))
        p.state = State.CLOSED
        ref = await self.capture()
        self.assertEqual(len(self.peers), 2)
        self.assertIsNone(await self.pair(ref, {}))

    async def test_abort_cancels_socket_and_no_stale_audio(self):
        reply = await self.pair(await self.capture())
        p = self.peers[0]
        async with self.play(reply):
            await asyncio.wait_for(p.answer.wait(), 1)
        await asyncio.wait_for(p.closed.wait(), 1)
        self.assertIsNone(self.bridge.current)
        self.assertIn("response.cancel", [i["type"] for i in p.sent])
        p.delta()
        new = await self.pair(await self.capture())
        self.assertEqual(len(self.peers), 2)
        self.peers[-1].done(status="incomplete")
        self.assertEqual(await self.read(new), CUE)

    async def test_no_close_on_critical_path_and_idle_expiry(self):
        self.bridge.provider.idle_seconds = 0.06
        reply = await self.pair(await self.capture())
        p = self.peers[0]
        p.hold_close.clear()
        try:
            p.delta()
            p.done()
            self.assertEqual(await self.read(reply), PCM)
            self.assertFalse(p.closed.is_set())
            await asyncio.sleep(0.1)
            self.assertIsNone(self.bridge.provider.socket)
        finally:
            p.hold_close.set()
        await asyncio.wait_for(p.closed.wait(), 1)

    async def test_new_paired_input_stops_pending_playback(self):
        first = await self.pair(await self.capture())
        old = self.peers[0]
        async with self.play(first) as c:
            old.delta()
            self.assertTrue(AudioChunk.is_type((await c.read_event()).type))
            reply = await self.pair(await self.capture())
            await asyncio.wait_for(old.closed.wait(), 1)
            self.assertTrue(AudioStop.is_type((await c.read_event()).type))
            self.assertTrue(SynthesizeStopped.is_type((await c.read_event()).type))
        self.assertIn("interrupted", self.log.getvalue())
        self.peers[-1].delta()
        self.peers[-1].done()
        self.assertEqual(await self.read(reply), PCM)

    async def test_missing_claim_and_overlap(self):
        with patch("live.CLAIM_TIMEOUT", 0.08):
            ref = await self.capture()
            async with self.client() as c:
                await c.write_event(Transcribe(context=CTX).event())
                self.assertTrue(Error.is_type((await c.read_event()).type))
            await asyncio.wait_for(self.peers[0].closed.wait(), 1)
            self.assertIsNone(await self.pair(ref))
            await self.pair(await self.capture())
            await asyncio.wait_for(self.peers[-1].closed.wait(), 1)
            self.assertIsNone(self.bridge.current)

    async def test_rate_limit_and_invalid_source(self):
        import time

        self.bridge.calls = [time.monotonic()] * 30
        self.assertEqual(await self.read(await self.pair(await self.capture())), CUE)
        self.assertFalse(self.peers)
        self.bridge.cfg["ha"] = "192.0.2.1"
        async with self.client() as c:
            self.assertIsNone(await c.read_event())

    async def test_failure_after_partial_delivery_marks_incomplete(self):
        reply = await self.pair(await self.capture())
        p = self.peers[0]
        p.delta()
        p.done(status="incomplete")
        self.assertEqual(await self.read(reply), PCM + CUE)
        self.assertIn("partial_with_cue", self.log.getvalue())
        await asyncio.wait_for(p.closed.wait(), 1)
