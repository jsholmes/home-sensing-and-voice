import asyncio
import time
import unittest
from unittest.mock import AsyncMock, patch

from facts import lookup_fact
from realtime import Bridge
from wyoming.asr import Transcript
from wyoming.client import AsyncTcpClient
from wyoming.handle import Handled
from wyoming.tts import Synthesize


class Trial(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bridge = Bridge({"ha": "127.0.0.1", "device": "demo"}, "dummy")
        self.server = await asyncio.start_server(self.bridge.handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]

    async def asyncTearDown(self):
        self.server.close()
        await self.server.wait_closed()

    async def exchange(self, event):
        async with AsyncTcpClient("127.0.0.1", self.port, read_timeout=2) as c:
            await c.write_event(event)
            return await c.read_event()

    def test_stale(self):
        t = time.time()
        for v, stamp in [(None, t), (1010, t), (67, t - 601), (70, t + 50), (True, t)]:
            result = lookup_fact(
                {"demo": {"v": v, "t": stamp}}, {"kind": "temperature", "room": "demo"}
            )
            self.assertIsNone(result.value)

    @patch("realtime.speak", new_callable=AsyncMock)
    async def test_other_device(self, speak):
        token = self.bridge.stash("turn", b"demo")
        await self.exchange(Transcript(token, context={"device_id": "other"}).event())
        speak.assert_not_awaited()

    @patch("realtime.speak", new_callable=AsyncMock)
    async def test_one_use(self, speak):
        speak.return_value = bytes(4800)
        req = Transcript(
            self.bridge.stash("turn", b"test"), context={"device_id": "demo"}
        ).event()
        token = Handled.from_event(await self.exchange(req)).text
        self.assertEqual((await self.exchange(req)).type, "error")
        speak.assert_awaited_once()
        synth = Synthesize(text=token).event()
        self.assertEqual((await self.exchange(synth)).type, "audio-start")
        self.assertEqual((await self.exchange(synth)).type, "error")

    @patch("realtime.speak", new_callable=AsyncMock)
    async def test_last_allowed_turn(self, speak):
        speak.return_value = bytes(4800)
        self.bridge.calls = [time.monotonic()] * 29
        req = Transcript(
            self.bridge.stash("turn", b"test"), context={"device_id": "demo"}
        ).event()
        self.assertEqual((await self.exchange(req)).type, "handled")
        speak.assert_awaited_once()
        self.assertEqual(len(self.bridge.calls), 30)
