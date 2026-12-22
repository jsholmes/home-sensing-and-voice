"""Exercise cancellation, delayed packets and failures without outside services."""

import asyncio
import unittest

from stream_trial import Peer, Preview, interruption_times, trial
from voice_trace import failure, parse


async def frames():
    for _ in range(6):
        yield bytes(960)
        await asyncio.sleep(0)


class StreamingTests(unittest.IsolatedAsyncioTestCase):
    async def test_preview_starts_before_provider_done(self):
        for mode in ("buffered", "preconnect", "stream"):
            with self.subTest(mode=mode):
                data = parse(await trial(mode, 1))
                attempt = data.attempts[0]
                self.assertIsNone(failure(data, attempt))
                first = attempt.first("first_chunk").t_ms
                done = attempt.first("provider_done").t_ms
                self.assertLessEqual(attempt.first("provider_first_audio").t_ms, first)
                self.assertEqual(first < done, mode == "stream")
                self.assertFalse(data.acoustic)

    async def test_upload_before_last_input_and_stop_before_commit(self):
        waiting = asyncio.Event()

        async def slow():
            yield bytes(960)
            waiting.set()
            await asyncio.Event().wait()

        peer = Peer(1, delay=0)
        player = Preview()
        task = asyncio.create_task(player.run(peer, slow()))
        await asyncio.wait_for(waiting.wait(), 1)
        self.assertEqual(peer.received, 960)
        await player.interrupt()
        self.assertTrue(task.cancelled())
        self.assertTrue(peer.closed)
        self.assertNotIn("response.create", peer.sent)
        self.assertFalse(player.pending)

    async def test_interrupt_overlap_and_fresh_turn(self):
        class Delayed(Peer):
            async def recv(self):
                if self.first.is_set():
                    await asyncio.Event().wait()
                return await super().recv()

        peer = Delayed(1, delay=0)
        player = Preview()
        task = asyncio.create_task(player.run(peer, frames()))
        await asyncio.wait_for(peer.first.wait(), 1)
        self.assertTrue(player.pending)
        with self.assertRaises(RuntimeError):
            await player.run(Peer(2), frames())
        await player.interrupt()
        await player.interrupt()
        self.assertTrue(task.cancelled())
        self.assertEqual(peer.sent.count("response.cancel"), 1)
        self.assertFalse(peer.frames)
        self.assertFalse(player.pending)
        self.assertTrue(peer.closed)
        next_peer = Peer(3, delay=0)
        expected = b"".join(next_peer.frames)
        await player.run(next_peer, frames())
        self.assertEqual(bytes(player.pending), expected)
        self.assertEqual(next_peer.sent.count("input_audio_buffer.append"), 6)
        self.assertNotIn("response.cancel", next_peer.sent)

    async def test_stop_measurement_counts_completed_stops(self):
        times = await interruption_times(2)
        self.assertEqual(len(times), 2)
        self.assertTrue(all(n >= 0 for n in times))

    async def test_disconnect_drops_queued_audio(self):
        class Lost(Peer):
            async def recv(self):
                if self.first.is_set():
                    raise EOFError
                return await super().recv()

        peer = Lost(2, delay=0)
        player = Preview()
        with self.assertRaises(EOFError):
            await player.run(peer, frames())
        self.assertTrue(peer.closed)
        self.assertFalse(player.pending)
        self.assertIsNone(player.active)
