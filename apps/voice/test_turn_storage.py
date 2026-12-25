"""Offline retention checks. No live audio, provider, OS credentials or house."""

import json
import tempfile
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import test_dialogue
import test_live
from diagnostics import Dialog, Journal, Record, files
from review_turns import private_json, review


class PairedRecording(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = test_dialogue.Rolling.asyncSetUp
    client = test_dialogue.Rolling.client
    read = test_dialogue.Rolling.read
    play = test_dialogue.Rolling.play
    enable = test_dialogue.Rolling.enable
    begin = test_dialogue.Rolling.begin
    request = test_dialogue.Rolling.request

    async def test_only_accepted_tls_turns_have_both_original_tracks(self):
        self.begin()
        path = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.bridge.journal = Journal(path, hours=48, record_audio=True)
        self.bridge.dialog = Dialog(60, self.bridge.journal, False)
        for depth, answer in [(0, "KEEP"), (1, "KEEP"), (2, "STOP")]:
            await self.request(depth, answer)
        await self.bridge.close()
        self.assertEqual(len(list(path.glob("*.json"))), 3)
        self.assertEqual(len(list(path.glob("*.wav"))), 4)
        for file in path.glob("*.wav"):
            with wave.open(str(file)) as wav:
                self.assertEqual(wav.readframes(wav.getnframes()), test_live.PCM)
        stop = max(path.glob("*.json"))
        self.assertEqual(private_json(stop)["outcome"], "ignored_followup")
        self.assertEqual(list(path.glob(stop.stem + "*.wav")), [])


class StorageTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.traces = self.root / "traces"
        self.history = self.root / "history"

    def journal(self):
        return Journal(self.traces, hours=48, archive=self.history, record_audio=True)

    def turn(self, j, decision="KEEP", outcome="answer_written"):
        start = time.monotonic()
        trace = Record(j, 1, "mock", start, "fake", "asr")
        trace.data["followup_decision"] = decision
        trace.input("Test sentence.", "partial")
        trace.output("mock", "Synthetic reply.", True)
        trace.event("demo", password="do not retain", example="ephemeral")
        trace.finish(outcome, None, {"submitted": start}, True)
        return trace

    async def test_split_lifetimes_late_transcript_and_pcm(self):
        j = self.journal()
        t = self.turn(j)
        await j.worker
        t.input("Final sentence.", "complete", "backup")
        await j.audio(t, bytearray(b"\x01\x00" * 800), bytearray(b"\x02\x00" * 1200))
        await j.close()
        paths = sorted(self.traces.glob("*.wav"))
        self.assertEqual(len(paths), 2)
        for path, rate, byte in zip(paths, (16000, 24000), (1, 2), strict=True):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with wave.open(str(path)) as f:
                self.assertEqual(
                    (f.getframerate(), f.getnchannels(), f.getsampwidth()), (rate, 1, 2)
                )
                self.assertEqual(f.readframes(rate), bytes([byte, 0]) * (rate // 20))
        self.assertNotIn("do not retain", (self.traces / t.name).read_text())
        before = time.time()
        with patch("time.time", return_value=before + 47 * 3600):
            self.assertEqual(len(list(files(self.traces, hours=48, sweep=True))), 1)
            self.assertEqual(review(self.traces, hours=48, retention=48)["reviewed"], 1)
            self.assertEqual(len(list(self.traces.glob("*.wav"))), 2)
        sentinel = self.traces / "unrelated.wav"
        sentinel.touch()
        with patch("time.time", return_value=before + 48 * 3600):
            self.assertEqual(list(files(self.traces, hours=48, sweep=True)), [])
            self.assertEqual(list(self.traces.iterdir()), [sentinel])
        saved = j.archive.get(t.data["id"])
        self.assertEqual(saved["user"]["text"], "Final sentence.")
        self.assertEqual(saved["assistant"][0]["text"], "Synthetic reply.")
        for k in (
            "events",
            "assessment",
            "times_ms",
            "calls",
            "ephemeral",
            "do not retain",
        ):
            self.assertNotIn(k, json.dumps(saved))

    async def test_blocked_input_never_persists_in_audio_or_history(self):
        j = self.journal()
        for decision, outcome in (
            ("STOP", "ignored_followup"),
            ("pending", "interrupted"),
            ("invalid", "aborted"),
            ("KEEP", "denied"),
            ("error", "ignored_followup"),
        ):
            t = self.turn(j, decision, outcome)
            await j.audio(t, bytearray(b"\x00" * 100), bytearray(b"\x00" * 100))
            await j.worker
            self.assertIsNone(j.archive.get(t.data["id"]))
            self.assertEqual(private_json(self.traces / t.name)["user"]["text"], "")
        await j.close()
        self.assertFalse(list(self.traces.glob("*.wav")))

    async def test_backfill_is_idempotent_default_is_unchanged(self):
        j = Journal(self.traces)
        t = self.turn(j)
        await j.audio(t, bytearray(b"\0" * 4), bytearray())
        await j.close()
        self.assertFalse(self.history.exists())
        self.assertFalse(list(self.traces.glob("*.wav")))
        for _ in range(2):
            active = self.journal()
            await active.close()
            self.assertEqual(len(active.archive.page()), 1)
            self.assertEqual(
                active.archive.get(t.data["id"])["user"]["text"], "Test sentence."
            )
        for bad in (-1, True, 49, 100000):
            with self.assertRaises(ValueError):
                Journal(self.traces, hours=bad)
