import asyncio
import sqlite3
import unittest
from contextlib import closing

from recall import Access, Conversation, SQLiteStore
from speaker import SCENARIOS, Candidate, Consent, assess, decide, parallel

CLEAR = (Candidate("a", 0.98), Candidate("b", 0.1))


class SpeakerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.roster = Consent()
        for name in ("a", "b"):
            self.roster.enroll("studio", name, approved=True)

    def hint(self, scores=CLEAR):
        return decide("studio", self.roster, scores)

    def test_no_implicit_enrollment_or_fallback_after_revocation(self):
        for value in (None, False, 1, "yes"):
            with self.assertRaises(PermissionError):
                self.roster.enroll("studio", "c", approved=value)
        self.assertIsNone(decide("another", self.roster, CLEAR).candidate)
        self.roster.revoke("studio", "a")
        self.assertIsNone(
            self.hint((Candidate("a", 0.99), Candidate("b", 0.91))).candidate
        )

    def test_unclear_malformed_and_duplicate_scores(self):
        for scores in [
            (),
            (Candidate("a", 0.5),),
            (Candidate("a", 0.96), Candidate("b", 0.95)),
            (Candidate("a", 0.91), Candidate("a", 0.21)),
            (Candidate("a", float("nan")),),
            (Candidate("a", True),),
            (Candidate("a", 1.01),),
            (Candidate("a", -1),),
        ]:
            with self.subTest(scores=scores):
                self.assertIsNone(self.hint(scores).candidate)
        self.assertEqual(self.hint(tuple(reversed(CLEAR))).candidate, "a")
        self.assertEqual(self.hint().confidence, 0.98)

    def test_even_confident_hints_cannot_authorize(self):
        db = self.enterContext(closing(sqlite3.connect(":memory:")))
        chat = Conversation(SQLiteStore(db))
        chat.remember(
            Access("studio", "a", ("a",), True),
            "demo",
            "approved summary",
            source="t1",
            ttl=100,
        )
        hint = self.hint()
        for user in (None, "b"):
            unverified = Access("studio", user, (hint.candidate,), True)
            self.assertIsNone(unverified.scope())
            self.assertIsNone(chat.recall(unverified, "demo").memory)
            with self.assertRaises(PermissionError):
                chat.forget(unverified, "t1")

    async def test_parallel_response_does_not_wait_for_a_hung_identifier(self):
        started = asyncio.Event()
        stopped = asyncio.Event()

        async def delayed():
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        async def dialogue():
            await started.wait()
            return "answer"

        result, hint = await asyncio.wait_for(
            parallel("studio", self.roster, delayed, dialogue, budget_ms=5000), 1
        )
        self.assertEqual(result, "answer")
        self.assertIsNone(hint.candidate)
        self.assertTrue(stopped.is_set())

    async def test_timeout_or_outage_keeps_ordinary_answer(self):
        async def late():
            await asyncio.Event().wait()

        async def offline():
            raise OSError("fake")

        async def dialogue():
            await asyncio.sleep(0.01)
            return "answer"

        for source in (late, offline):
            result, hint = await parallel(
                "studio", self.roster, source, dialogue, budget_ms=1
            )
            self.assertEqual(result, "answer")
            self.assertIsNone(hint.candidate)

    async def test_revocation_while_speaking(self):
        ready = asyncio.Event()

        async def identify():
            ready.set()
            return CLEAR

        async def dialogue():
            await ready.wait()
            self.roster.revoke("studio", "a")
            return "done"

        _, hint = await parallel("studio", self.roster, identify, dialogue)
        self.assertIsNone(hint.candidate)

    def test_fixture_counts_failures_separately(self):
        report = assess(SCENARIOS)
        self.assertEqual(report["false_accepts"], 1)
        self.assertEqual(report["false_rejects"], 1)
        self.assertEqual(report["wrong_known"], 1)
        self.assertGreaterEqual(report["p95_ms"], report["median_ms"])

    async def test_candidate_when_available_and_no_lookups_without_consent(self):
        calls = []

        async def identify():
            calls.append("called")
            return CLEAR

        async def dialogue():
            await asyncio.sleep(0)
            return "answer"

        answer, hint = await parallel("studio", self.roster, identify, dialogue)
        self.assertEqual((answer, hint.candidate), ("answer", "a"))
        _, unknown = await parallel("remote", self.roster, identify, dialogue)
        self.assertIsNone(unknown.candidate)
        self.assertEqual(calls, ["called"])

    async def test_no_hint_if_optional_source_ignores_timeout(self):
        async def identify():
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                return CLEAR

        async def dialogue():
            await asyncio.sleep(0.02)

        _, hint = await parallel("studio", self.roster, identify, dialogue, budget_ms=1)
        self.assertIsNone(hint.candidate)

    async def test_dialogue_cancellation_cleans_up_pending_work(self):
        stopped = asyncio.Event()

        async def identify():
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        async def dialogue():
            await asyncio.sleep(0)
            raise asyncio.CancelledError

        with self.assertRaises(asyncio.CancelledError):
            await parallel("studio", self.roster, identify, dialogue)
        self.assertTrue(stopped.is_set())
