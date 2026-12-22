"""Run the real Wyoming conversation + TTS stages without credentials or hardware."""

import asyncio
import base64
import json
import struct
import time
import unittest
from unittest.mock import AsyncMock, patch

from realtime import Bridge
from wyoming.asr import Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.client import AsyncTcpClient
from wyoming.handle import Handled
from wyoming.tts import Synthesize

ANSWER = b"\x01\x02" * 5000


class FailureTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bridge = Bridge({"ha": "127.0.0.1", "device": "demo"}, "unused")
        server = await asyncio.start_server(self.bridge.handle, "127.0.0.1", 0)
        await self.enterAsyncContext(server)
        self.port = server.sockets[0].getsockname()[1]

    async def exchange(self, request):
        events = []
        async with AsyncTcpClient("127.0.0.1", self.port, read_timeout=2) as client:
            await client.write_event(request.event())
            while (event := await client.read_event()) is not None:
                events.append(event)
        return events

    async def converse(self, turn=None):
        ref = turn or self.bridge.stash("turn", b"question")
        request = Transcript(ref, context={"device_id": "demo"})
        result = await self.exchange(request)
        self.assertEqual([e.type for e in result], ["handled"])
        reply = Handled.from_event(result[0])
        self.assertFalse(reply.continue_conversation)
        self.assertTrue(reply.text.startswith("reply"))
        self.assertEqual([e.type for e in await self.exchange(request)], ["error"])
        return reply.text

    async def play(self, reply):
        request = Synthesize(text=reply)
        events = await self.exchange(request)
        self.assertTrue(AudioStart.is_type(events[0].type))
        start = AudioStart.from_event(events[0])
        self.assertEqual((start.rate, start.width, start.channels), (24000, 2, 1))
        self.assertTrue(AudioStop.is_type(events[-1].type))
        chunks = events[1:-1]
        self.assertTrue(chunks and all(AudioChunk.is_type(e.type) for e in chunks))
        self.assertEqual([e.type for e in await self.exchange(request)], ["error"])
        return b"".join(AudioChunk.from_event(e).audio for e in chunks)

    async def check_cue(self, reply):
        pcm = await self.play(reply)
        self.assertFalse(ANSWER in pcm, "partial audio escaped")
        self.assertTrue(0.15 <= len(pcm) / 48000 <= 0.8)
        peak = max(abs(sample) for (sample,) in struct.iter_unpack("<h", pcm))
        self.assertTrue(1000 < peak < 10000)
        return pcm

    async def check_recovery(self):
        self.assertFalse(self.bridge.active)
        with patch("realtime.speak", return_value=ANSWER) as speak:
            self.assertEqual(await self.play(await self.converse()), ANSWER)
            speak.assert_awaited_once()
        self.assertFalse(self.bridge.pending)

    async def test_provider_failures(self):
        delta = {
            "type": "response.output_audio.delta",
            "delta": base64.b64encode(ANSWER).decode(),
        }
        done = {"type": "response.done", "response": {"status": "completed"}}
        cases = {
            "incomplete": [
                delta,
                {"type": "response.done", "response": {"status": "incomplete"}},
            ],
            "empty": [done],
            "silence": [dict(delta, delta="AAAAAA=="), done],
            "truncated": [dict(delta, delta="AQ=="), done],
            "bad data": [delta, dict(delta, delta="!"), done],
            "provider": [delta, {"type": "error", "error": {"code": "offline"}}],
            "timeout": [delta, TimeoutError()],
            "disconnect": [delta, EOFError()],
        }
        cue = None
        for case, messages in cases.items():
            with self.subTest(case=case), patch("realtime.connect") as connect:
                ws = connect.return_value.__aenter__.return_value
                ws.recv.side_effect = [
                    '{"type":"session.created"}',
                    '{"type":"session.updated"}',
                    *(json.dumps(m) if isinstance(m, dict) else m for m in messages),
                ]
                result = await self.check_cue(await self.converse())
                connect.assert_called_once()
                if cue is not None:
                    self.assertEqual(result, cue)
                cue = result
                await self.check_recovery()

    async def test_busy_preserves_active_turn(self):
        started = asyncio.Event()
        release = asyncio.Event()

        async def slow(*args):
            started.set()
            await release.wait()
            return ANSWER

        with patch("realtime.speak", side_effect=slow) as speak:
            first = asyncio.create_task(self.converse())
            try:
                await asyncio.wait_for(started.wait(), 2)
                await self.check_cue(await self.converse())
                self.assertTrue(self.bridge.active)
                speak.assert_awaited_once()
            finally:
                release.set()
                reply = await first
            self.assertEqual(await self.play(reply), ANSWER)
        await self.check_recovery()

    async def test_budget(self):
        self.bridge.calls = [time.monotonic()] * 30
        with patch("realtime.speak") as speak:
            await self.check_cue(await self.converse())
            speak.assert_not_awaited()
        self.bridge.calls = [time.monotonic() - 3601] * 30
        await self.check_recovery()

    async def test_expired_turn_and_reply(self):
        with patch("realtime.REFERENCE_TTL", 0):
            turn = self.bridge.stash("turn", b"old question")
            reply = self.bridge.stash("reply", ANSWER)
        # Exercise timer cleanup without relying on wall-clock scheduling.
        self.bridge._expire(reply)
        self.assertNotIn(reply, self.bridge.pending)
        with patch(
            "realtime.speak", new_callable=AsyncMock, return_value=ANSWER
        ) as speak:
            await self.check_cue(await self.converse(turn))
            await self.check_cue(reply)
            speak.assert_not_awaited()
        await self.check_recovery()

    async def test_expiry_does_not_depend_on_timer_scheduling(self):
        with patch("realtime.REFERENCE_TTL", 0):
            token = self.bridge.stash("reply", ANSWER)
            self.assertIsNone(self.bridge.take(token))
            with self.assertRaises(KeyError):
                self.bridge.take(token)
        with patch("realtime.REFERENCE_TTL", -41):
            token = self.bridge.stash("reply", ANSWER)
            with self.assertRaises(KeyError):
                self.bridge.take(token)

    async def test_cancelled_call_releases_slot_without_speaking(self):
        with (
            patch("realtime.speak", side_effect=asyncio.CancelledError),
            self.assertRaises(asyncio.CancelledError),
        ):
            await self.bridge.answer(self.bridge.stash("turn", b"question"))
        await self.check_recovery()

    async def test_unknown_references_never_play(self):
        with patch("realtime.speak") as speak:
            for request in [
                Transcript("turnfake", context={"device_id": "demo"}),
                Synthesize("replyfake"),
                Synthesize("error"),
            ]:
                self.assertEqual(
                    [e.type for e in await self.exchange(request)], ["error"]
                )
            speak.assert_not_awaited()
