"""Simulated provider session lifetime during a stock Wyoming turn."""

import asyncio
import json
import unittest
from unittest.mock import patch

from realtime import Bridge
from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioStop
from wyoming.client import AsyncTcpClient
from wyoming.handle import Handled


class PreconnectTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bridge = Bridge(
            {"ha": "127.0.0.1", "device": "demo", "preconnect": True}, "dummy"
        )
        server = await asyncio.start_server(self.bridge.handle, "127.0.0.1", 0)
        await self.enterAsyncContext(server)
        self.port = server.sockets[0].getsockname()[1]
        self.connect = self.enterContext(patch("realtime.connect"))
        self.context = self.connect.return_value
        self.ws = self.context.__aenter__.return_value
        self.ws.recv.side_effect = [
            '{"type":"session.created"}',
            '{"type":"session.updated"}',
            '{"type":"response.output_audio.delta","delta":"AQI="}',
            '{"type":"response.done","response":{"status":"completed"}}',
        ]

    def sent(self):
        return [json.loads(c.args[0])["type"] for c in self.ws.send.await_args_list]

    def client(self):
        return AsyncTcpClient("127.0.0.1", self.port, read_timeout=2)

    async def capture(self):
        async with self.client() as client:
            await client.write_event(Transcribe(language="en").event())
            await client.write_event(AudioChunk(16000, 2, 1, bytes(16000)).event())
            await client.write_event(AudioStop().event())
            return Transcript.from_event(await client.read_event()).text

    async def test_prepares_once_and_only_uploads_after_device_check(self):
        ref = await self.capture()
        self.assertEqual(self.sent(), ["session.update"])
        async with self.client() as client:
            await client.write_event(
                Transcript(ref, context={"device_id": "other"}).event()
            )
            await client.read_event()
        self.assertEqual(self.sent(), ["session.update"])
        async with self.client() as client:
            await client.write_event(
                Transcript(ref, context={"device_id": "demo"}).event()
            )
            reply = Handled.from_event(await client.read_event()).text
        self.assertEqual(self.bridge.take(reply), bytes([1, 2]))
        self.assertEqual(
            self.sent(),
            [
                "session.update",
                "input_audio_buffer.append",
                "input_audio_buffer.commit",
                "response.create",
            ],
        )
        self.connect.assert_called_once()
        self.context.__aexit__.assert_awaited_once()

    async def test_off_by_default(self):
        self.bridge.cfg.pop("preconnect")
        await self.capture()
        self.connect.assert_not_called()

    async def test_expired_unused_session_closes_and_falls_back(self):
        with patch("realtime.IDLE_SECONDS", 0):
            self.bridge.prime()
            slot = self.bridge.standby
            await asyncio.wait_for(slot.task, 1)
        self.context.__aexit__.assert_awaited_once()
        self.assertEqual(self.sent(), ["session.update"])
        with patch("realtime.speak", return_value=b"ok") as buffered:
            result = await self.bridge.answer(self.bridge.stash("turn", b"new"))
            buffered.assert_awaited_once()
            self.assertEqual(result, b"ok")

    async def test_cap_prevents_preconnection(self):
        import time

        self.bridge.calls = [time.monotonic()] * 30
        await self.capture()
        self.connect.assert_not_called()

    async def test_shutdown_closes_even_an_unclaimed_connection(self):
        await self.capture()
        await self.capture()
        self.connect.assert_called_once()
        await self.bridge.close()
        self.context.__aexit__.assert_awaited_once()
        self.assertEqual(self.sent(), ["session.update"])

    async def test_disconnected_provider_is_not_retried_after_upload(self):
        from realtime import CUE

        self.ws.recv.side_effect = [
            '{"type":"session.created"}',
            '{"type":"session.updated"}',
            EOFError(),
        ]
        ref = await self.capture()
        result = await self.bridge.answer(ref)
        self.assertEqual(result, CUE)
        self.assertEqual(self.sent().count("input_audio_buffer.append"), 1)
        self.assertIsNone(self.bridge.standby)
        self.assertFalse(self.bridge.active)
        self.context.__aexit__.assert_awaited_once()

    async def test_no_reuse_across_paired_turns(self):
        self.ws.recv.side_effect = [
            '{"type":"session.created"}',
            '{"type":"session.updated"}',
            '{"type":"response.output_audio.delta","delta":"AQI="}',
            '{"type":"response.done","response":{"status":"completed"}}',
        ] * 2
        for _ in range(2):
            ref = await self.capture()
            self.assertEqual(await self.bridge.answer(ref), bytes((1, 2)))
        self.assertEqual(self.connect.call_count, 2)
        self.assertEqual(self.context.__aexit__.await_count, 2)
