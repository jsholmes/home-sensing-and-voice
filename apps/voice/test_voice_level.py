"""Synthetic streaming regression tests. No recorded speech or hardware."""

import math
import struct
import unittest

from voice_level import SpeechLevel


def encode(values):
    return struct.pack(f"<{len(values)}h", *values)


def decode(data):
    return struct.unpack(f"<{len(data) // 2}h", data)


class LevelTests(unittest.TestCase):
    def test_default_is_bit_exact_without_buffering(self):
        level = SpeechLevel(0)
        for sample in (-32768, -1, 0, 1, 32767):
            frame = encode([sample])
            self.assertEqual(level.process(frame), frame)
        self.assertEqual(level.process(b"", final=True), b"")

    def test_gain_and_silence_even_for_very_short_replies(self):
        samples = [0, -500, 1, 0, 500]
        for db in (0.25, 6, 14, 17, 18):
            level = SpeechLevel(db)
            output = level.process(encode(samples))
            output += level.process(b"", final=True)
            self.assertEqual(
                decode(output),
                tuple(round(x * 10 ** (db / 20)) for x in samples),
            )
            self.assertEqual(level.process(b"", final=True), b"")

    def test_stream_matches_one_shot_at_packet_boundaries(self):
        values = [round(2500 * math.sin(i / 17)) for i in range(5151)]
        for i in (0, 119, 120, 1001, 4952, 5150):
            values[i] = -32768 if i % 2 else 32767
        pcm = encode(values)
        expected = SpeechLevel(17).process(pcm, final=True)
        self.assertEqual(len(expected), len(pcm))
        self.assertLessEqual(max(map(abs, decode(expected))), 20800)
        for size in (2, 232, 240, 480, 2048, 4800):
            with self.subTest(size=size):
                level = SpeechLevel(17)
                parts = []
                for i in range(0, len(pcm), size):
                    parts.append(level.process(pcm[i : i + size]))
                    self.assertLess(len(level.pending), 240)
                parts.append(level.process(b"", final=True))
                self.assertEqual(b"".join(parts), expected)

    def test_softens_before_peak_and_recovers_without_bleeding_across_turns(self):
        level = SpeechLevel(18)
        frame = encode([900] * 240)
        first = decode(level.process(frame))
        self.assertEqual(len(first), 120)
        self.assertEqual(first[0], 7149)
        ramp = decode(level.process(encode([-32768] + [900] * 119)))
        self.assertGreater(ramp[0], ramp[-1])
        peak = decode(level.process(encode([900] * 6000), final=True))
        self.assertEqual(peak[0], -20800)
        self.assertLess(abs(ramp[-1] - peak[1]), 70)
        self.assertLess(peak[240], peak[-1])
        self.assertEqual(peak[-1], first[0])
        self.assertEqual(decode(SpeechLevel(18).process(frame)), first)

    def test_sustained_loud_input_has_a_separate_limit(self):
        dense = encode([16000, -16000] * 480)
        self.assertEqual(
            SpeechLevel(18).process(dense, final=True), encode([7400, -7400] * 480)
        )

    def test_odd_frame_rejected(self):
        with self.assertRaises(ValueError):
            SpeechLevel(9).process(b"\x00")
