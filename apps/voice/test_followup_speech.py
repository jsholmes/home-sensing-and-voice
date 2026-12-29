"""Offline streaming checks with synthetic samples and a deterministic scorer."""

import tempfile
import unittest
from pathlib import Path

from followup_speech import BLOCK, SpeechGate, load_detector


class SpeechTests(unittest.TestCase):
    def test_chunk_boundaries_and_final_partial_frame(self):
        audio = bytes(BLOCK * 2) + b"\x01\x23" * 51
        for size in (2, 40, 320, 640, 960, 1024, 4096):
            seen = []

            def score(frame, gain, seen=seen):
                seen.append(frame)
                self.assertEqual(len(frame), BLOCK)
                return 0.51 if b"\x01\x23" in frame else 0.01

            gate = SpeechGate(lambda: score)
            for i in range(0, len(audio), size):
                self.assertFalse(gate.feed(audio[i : i + size]))
            self.assertTrue(gate.finish())
            self.assertEqual(b"".join(seen), audio.ljust(BLOCK * 3, b"\0"))
            self.assertFalse(gate.samples)

    def test_brief_noise_versus_quiet_sustained_words(self):
        values = iter([0.40, 0.36, 0.1, 0.15, 0.01])
        noise = SpeechGate(lambda: lambda *_: next(values))
        self.assertFalse(noise.feed(bytes(BLOCK * 5)))
        self.assertFalse(noise.finish())
        words = SpeechGate(lambda: lambda *_: 0.26)
        self.assertFalse(words.feed(bytes(BLOCK * 2)))
        self.assertTrue(words.feed(bytes(BLOCK)))
        self.assertFalse(words.failed)

    def test_quiet_rescue_uses_new_state_and_original_samples(self):
        calls = []
        raw = b"\x02\x00" * (BLOCK // 2)

        def fresh():
            calls.append([])

            def score(frame, gain):
                calls[-1].append((frame, gain))
                return 0.6 if gain > 1 else 0.1

            return score

        gate = SpeechGate(fresh)
        self.assertFalse(gate.feed(raw))
        self.assertTrue(gate.finish())
        self.assertEqual(calls, [[(raw, 1.0)], [(raw, 32.0)]])
        self.assertFalse(gate.failed)

    def test_silence_does_not_use_gain_and_runtime_faults_pass_to_existing_check(self):
        silence = SpeechGate(lambda: lambda _frame, gain: 1 if gain > 1 else 0)
        self.assertFalse(silence.feed(bytes(BLOCK * 3)))
        self.assertFalse(silence.finish())

        def broken(*_):
            raise RuntimeError("fixture failure")

        for scorer in (broken, lambda *_: float("nan"), lambda *_: -1):
            gate = SpeechGate(lambda scorer=scorer: scorer)
            self.assertTrue(gate.feed(bytes(BLOCK)))
            self.assertTrue(gate.failed)
            late = SpeechGate(lambda scorer=scorer: scorer)
            self.assertFalse(late.feed(bytes(20)))
            self.assertTrue(late.finish())
            self.assertTrue(late.failed)

    def test_unpinned_model_rejected_before_runtime_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp).resolve() / "invalid.onnx"
            path.write_bytes(b"not a real model")
            path.chmod(0o664)
            with self.assertRaisesRegex(ValueError, "Invalid speech model"):
                load_detector(path)
            path.chmod(0o600)
            with self.assertRaisesRegex(ValueError, "Unexpected speech model"):
                load_detector(path)
            link = path.with_suffix(".link")
            link.symlink_to(path)
            with self.assertRaisesRegex(ValueError, "Invalid speech model"):
                load_detector(link)
