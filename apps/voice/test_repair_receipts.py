"""Operator-supplied repair metadata is separate from the original evidence."""

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import record_repair
from console_data import summary
from diagnostics import Record, files
from review_turns import private_json, review
from test_turn_assessment import FINDING


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.entry = self.turn(1)
        self.revision = "a" * 40
        self.note = "Checked the limited projection with synthetic fixtures."

    def turn(self, n, finding=FINDING):
        t = Record(None, n, "sample", time.monotonic() - 430, "fake", "fake")
        t.input("A sample question", "complete")
        t.output("reply", "Sample answer", True)
        t.finish("answer_written", None, {}, False)
        t.data["assessment"] = {"state": "complete", "finding": finding}
        p = self.root / t.name
        p.write_text(json.dumps(t.data))
        p.chmod(0o600)
        return p

    def log(self, path, **changes):
        data = {
            "release": self.revision,
            "passed": 10,
            "note": self.note,
            "state": "deployed",
        }
        return record_repair.record(
            self.root, path.stem[-16:], 48, **{**data, **changes}
        )

    def test_deployed_is_separate_and_recurrence_is_new_work(self):
        original = self.entry.read_bytes()
        self.assertEqual(len(review(self.root)["opportunities"]), 1)
        self.log(self.entry)
        self.log(self.entry)
        self.assertEqual(self.entry.read_bytes(), original)
        result = review(self.root)
        self.assertEqual(result["opportunities"], [])
        self.assertEqual(result["repairs"], {"deployed": 1})
        self.assertEqual(result["flagged"], 1)
        self.assertNotIn(self.note, str(result))
        self.assertEqual(result["cases"][0]["repair"]["release"], self.revision)
        row = summary(self.entry, private_json(self.entry))
        self.assertEqual(row["repair"]["note"], self.note)
        self.assertTrue(row["flagged"])
        self.assertEqual(row["review"]["verdict"], FINDING["verdict"])
        other = self.turn(2)
        self.assertEqual(
            review(self.root)["opportunities"][0]["case"], other.stem[-16:]
        )
        self.log(self.entry, state="verified")
        self.assertEqual(review(self.root)["repairs"], {"verified": 1})
        self.log(self.entry, state="reopened")
        self.assertEqual(review(self.root)["opportunities"][0]["turns"], 2)

    def test_cannot_close_on_wrong_or_unsafe_evidence(self):
        record = self.entry.with_suffix(".repair.json")
        for changes in (
            {"passed": 0},
            {"state": "verified"},
            {"release": "main"},
            {"note": "\n"},
        ):
            with self.assertRaises(ValueError):
                self.log(self.entry, **changes)
        self.log(self.entry)
        self.assertEqual(record.stat().st_mode & 0o777, 0o600)
        record.chmod(0o644)
        self.assertEqual(len(review(self.root)["opportunities"]), 1)
        record.chmod(0o600)
        with self.assertRaises(ValueError):
            self.log(self.entry, release="b" * 40, state="verified")
        other = self.turn(2)
        link = other.with_suffix(".repair.json")
        link.symlink_to(record)
        self.assertEqual(len(review(self.root)["opportunities"]), 1)
        with self.assertRaises((ValueError, OSError)):
            self.log(other)
        self.assertTrue(link.is_symlink())
        d = private_json(self.entry)
        d["user"]["text"] = "Changed evidence"
        self.entry.write_text(json.dumps(d))
        self.assertEqual(review(self.root)["opportunities"][0]["turns"], 2)

    def test_clean_and_rejected_turns_are_ineligible_and_receipt_expires(self):
        r = self.turn(
            2, {**FINDING, "verdict": "fulfilled", "expected": "", "test": ""}
        )
        with self.assertRaises(ValueError):
            self.log(r)
        data = private_json(r)
        data.update(
            outcome="ignored_followup",
            assessment={"state": "complete", "finding": FINDING},
        )
        r.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            self.log(r)
        self.log(self.entry)
        with patch("time.time", return_value=time.time() + 49 * 3600):
            self.assertEqual(list(files(self.root, sweep=True, hours=48)), [])
            self.assertFalse(self.entry.with_suffix(".repair.json").exists())
