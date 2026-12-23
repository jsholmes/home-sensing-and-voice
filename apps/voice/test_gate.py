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
