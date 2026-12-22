"""No speaker, sensor, network or persistent user data."""

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from recall import Access, Conversation, SQLiteStore

OWNER = Access("demo", "reader", ("reader",), private_output=True)
TOPIC = "studio.weather"
SUMMARY = "Earlier the studio felt like a winter morning."


class RecallTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(root) / "trial.sqlite"
        self.now = 1000
        self.start()

    def start(self):
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.store = SQLiteStore(self.db)
        self.chat = Conversation(self.store, clock=lambda: self.now)

    def save(self, who=OWNER, source="turn1", summary=SUMMARY, ttl=3600):
        return self.chat.remember(who, TOPIC, summary, source=source, ttl=ttl)

    def test_recall_after_restart_has_provenance_but_no_implicit_focus(self):
        self.save()
        self.assertEqual(self.chat.recall(OWNER).memory.summary, SUMMARY)
        self.db.close()
        self.now += 3200
        self.start()
        self.assertEqual(self.chat.recall(OWNER).status, "missing")
        memory = self.chat.recall(OWNER, TOPIC).memory
        self.assertEqual(
            (memory.summary, memory.source, memory.created, memory.expires),
            (SUMMARY, "turn1", 1000, 4600),
        )
        self.assertEqual(self.chat.recall(OWNER).memory, memory)

    def test_speaker_guess_is_not_an_access_grant(self):
        self.save()
        for viewer in (
            Access("demo"),
            Access("demo", None, ("reader",), True),
            Access("demo", "reader", (), True),
            Access("demo", "reader", ("reader", "visitor"), True),
            Access("demo", "reader", ("visitor",), True),
            Access("demo", "reader", ("reader",), False),
        ):
            with self.subTest(viewer=viewer):
                result = self.chat.recall(viewer, TOPIC)
                self.assertEqual(result.status, "unavailable")
                self.assertIsNone(result.memory)
                with self.assertRaises(PermissionError):
                    self.save(viewer)
                with self.assertRaises(PermissionError):
                    self.chat.forget(viewer, "turn1")
                with self.assertRaises(PermissionError):
                    self.chat.correct(viewer, "turn1", "oops", correction="turn2")
        self.assertEqual(self.chat.recall(OWNER, TOPIC).memory.summary, SUMMARY)

    def test_unverified_requests_never_touch_retrieval(self):
        store = Mock()
        result = Conversation(store).recall(Access("demo"), TOPIC)
        self.assertEqual(result.status, "unavailable")
        self.assertFalse(store.mock_calls)

    def test_scope_and_session_changes(self):
        self.save()
        for other in (
            Access("remote", "reader", ("reader",), True),
            Access("demo", "guest", ("guest",), True),
        ):
            self.assertEqual(self.chat.recall(other, TOPIC).status, "missing")
            self.assertFalse(self.chat.forget(other, "turn1"))
            self.assertFalse(
                self.chat.correct(other, "turn1", "other", correction="turn3")
            )
            self.save(other, summary="A different story.")
            self.assertEqual(self.chat.recall(OWNER).status, "missing")
            self.assertEqual(self.chat.recall(OWNER, TOPIC).memory.summary, SUMMARY)

    def test_conflict_and_explicit_correction(self):
        self.save()
        self.save(source="turn2", summary="The studio felt hot.")
        result = self.chat.recall(OWNER, TOPIC)
        self.assertEqual(result.status, "conflict")
        self.assertIsNone(result.memory)
        self.now += 15
        self.assertTrue(self.chat.correct(OWNER, "turn2", SUMMARY, correction="turn3"))
        memory = self.chat.recall(OWNER, TOPIC).memory
        self.assertEqual(
            (memory.source, memory.correction, memory.expires), ("turn2", "turn3", 4600)
        )
        self.assertEqual(memory.summary, SUMMARY)

    def test_forget_removes_content_after_restart(self):
        self.save()
        self.assertTrue(self.chat.forget(OWNER, "turn1"))
        self.assertFalse(self.chat.forget(OWNER, "turn1"))
        self.db.close()
        self.start()
        self.assertEqual(self.chat.recall(OWNER, TOPIC).status, "missing")
        self.assertNotIn(SUMMARY, "\n".join(self.db.iterdump()))

    def test_expiration_cannot_be_extended_by_correction(self):
        self.save(ttl=10)
        self.now += 10
        self.assertFalse(self.chat.correct(OWNER, "turn1", "write", correction="turn2"))
        self.assertEqual(self.chat.recall(OWNER, TOPIC).status, "missing")
        self.assertNotIn(SUMMARY, "\n".join(self.db.iterdump()))

    def test_bad_inputs(self):
        for ttl in [0, -1, True, float("nan"), float("inf")]:
            with self.subTest(ttl=ttl), self.assertRaises(ValueError):
                self.save(ttl=ttl)
        for summary in ["   ", "x" * 513]:
            with self.assertRaises(ValueError):
                self.save(summary=summary)

    def test_musical_follow_up(self):
        from demo_recall import replay

        lines = replay()
        self.assertIn("What mood", lines[2])
        self.assertIn("Winter", lines[3])
        self.assertIn("turn1", lines[4])
        self.assertIn("Summer", lines[5])
        self.assertIn("What mood", lines[6])

    def test_failed_reference_resets_focus_and_prevents_accidental_substitution(self):
        self.save()
        self.assertEqual(self.chat.recall(OWNER, "elsewhere").status, "missing")
        self.assertEqual(self.chat.recall(OWNER).status, "missing")

    def test_correction_replaces_original_without_extending_retention(self):
        self.save()
        self.now += 20
        self.assertTrue(
            self.chat.correct(OWNER, "turn1", "Updated.", correction="turn2")
        )
        self.db.close()
        self.start()
        result = self.chat.recall(OWNER, TOPIC)
        self.assertEqual(result.memory.summary, "Updated.")
        self.assertEqual(result.memory.correction, "turn2")
        self.assertEqual(result.memory.expires, 4600)
        self.assertNotIn(SUMMARY, "\n".join(self.db.iterdump()))

    def test_replayed_source_cannot_change_a_summary_or_reset_expiry(self):
        self.save(ttl=60)
        self.now += 30
        with self.assertRaises(ValueError):
            self.save(summary="Overwrite", ttl=600)
        result = self.chat.recall(OWNER, TOPIC)
        self.assertEqual(result.memory.summary, SUMMARY)
        self.assertEqual(result.memory.expires, 1060)
