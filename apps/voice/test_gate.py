"""No Home Assistant runtime or provider required."""

import unittest
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace as NS

spec = spec_from_file_location(
    "input_gate",
    Path(__file__).parent / "home_assistant/custom_components/jarvis_input/gate.py",
)
gate = module_from_spec(spec)
spec.loader.exec_module(gate)


class GateTests(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(device_id="unit", satellite_id="station", pipeline_id="one")
        self.run = NS(
            id="run",
            device_id="unit",
            satellite_id="station",
            pipeline=NS(
                stt_engine="test",
                tts_engine="tts.jarvis_voice",
                conversation_engine="conversation.jarvis_realtime",
                prefer_local_intents=False,
            ),
            start_stage="stt",
            end_stage="tts",
        )
        self.active = {"run": self.run}
        self.runtime = NS(
            device_audio_queues={},
            pipeline_runs=NS(_pipeline_runs={"one": self.active}),
        )

    def witness(self):
        return gate.paired_frames(
            self.runtime,
            self.cfg,
            "test",
            lambda queue: NS(queue=queue, overflow=False),
        )

    def test_check_each_object_not_just_content(self):
        with self.witness() as verify:
            q = self.runtime.device_audio_queues["unit"].queue
            data = bytes(320)
            q.put_nowait(data)
            verify(data)
            q.put_nowait(data)
            with self.assertRaises(gate.PairError):
                verify(bytes(bytearray(data)))
            with self.assertRaises(gate.PairError):
                verify(data)
        self.assertFalse(self.runtime.device_audio_queues)

    def test_other_capture_never_replaced_or_removed(self):
        existing = object()
        self.runtime.device_audio_queues["unit"] = existing
        with self.assertRaises(gate.PairError), self.witness():
            pass
        self.assertIs(self.runtime.device_audio_queues.pop("unit"), existing)
        with self.witness() as verify:
            self.runtime.device_audio_queues["unit"] = existing
            with self.assertRaises(gate.PairError):
                verify(b"x")
        self.assertIs(self.runtime.device_audio_queues["unit"], existing)

    def test_overlap_and_wrong_assistant_rejected(self):
        with self.witness() as verify:
            self.active["second"] = self.run
            with self.assertRaises(gate.PairError):
                verify(b"")
        with self.assertRaises(gate.PairError), self.witness():
            pass
        del self.active["second"]
        self.run.pipeline.conversation_engine = "conversation.other"
        with self.assertRaises(gate.PairError), self.witness():
            pass

    def test_reject_stt_only_or_another_satellite(self):
        for k in ("device_id", "satellite_id", "start_stage", "end_stage"):
            before = getattr(self.run, k)
            setattr(self.run, k, "other")
            with self.assertRaises(gate.PairError), self.witness():
                pass
            setattr(self.run, k, before)


class ParallelFrames(unittest.IsolatedAsyncioTestCase):
    setUp = GateTests.setUp

    def add_peer(self):
        peer = NS(**vars(self.run))
        peer.id, peer.device_id, peer.satellite_id = "other", "second", "another"
        self.active[peer.id] = peer
        return peer

    @staticmethod
    def factory(queue):
        return NS(queue=queue, overflow=False)

    async def identify(self, stream):
        return await gate.identify(self.runtime, self.cfg, "test", self.factory, stream)

    async def test_two_live_sources_in_reverse_order(self):
        import asyncio

        peer = self.add_peer()
        ready = asyncio.Event()
        start = asyncio.Event()
        overlap = asyncio.Barrier(2)
        frame = bytes(640)

        async def consume(run):
            async def frames():
                if run is self.run:
                    ready.set()
                    await start.wait()
                else:
                    await ready.wait()
                    start.set()
                for _ in range(4):
                    self.runtime.device_audio_queues[run.device_id].queue.put_nowait(
                        frame
                    )
                    yield frame

            stream = frames()
            picked, first = await self.identify(stream)
            self.assertIs(first, frame)
            self.assertIs(picked, run)
            cfg = dict(self.cfg, device_id=run.device_id, satellite_id=run.satellite_id)
            with gate.paired_frames(
                self.runtime, cfg, "test", self.factory, selected=picked
            ) as check:
                await overlap.wait()
                async for data in stream:
                    check(data)

        async with asyncio.timeout(1):
            await asyncio.gather(consume(self.run), consume(peer))
        self.assertFalse(self.runtime.device_audio_queues)

    async def test_wrong_task_and_external_capture_are_never_matched(self):
        import asyncio

        peer = self.add_peer()
        external = object()
        self.runtime.device_audio_queues[peer.device_id] = external

        async def frames():
            frame = bytes(640)

            async def unrelated():
                self.runtime.device_audio_queues["unit"].queue.put_nowait(frame)

            await asyncio.create_task(unrelated())
            yield frame

        picked, _ = await self.identify(frames())
        self.assertIsNone(picked)
        self.assertEqual(self.runtime.device_audio_queues, {"second": external})

    async def test_cancel_and_duplicate_clean_up(self):
        import asyncio

        started = asyncio.Event()

        async def waiting():
            started.set()
            await asyncio.Event().wait()
            yield b""

        task = asyncio.create_task(self.identify(waiting()))
        await started.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(self.runtime.device_audio_queues)
        peer = self.add_peer()
        peer.device_id = self.run.device_id

        async def frames():
            self.assertFalse(self.runtime.device_audio_queues)
            yield bytes(640)

        match, _ = await self.identify(frames())
        self.assertIsNone(match)
