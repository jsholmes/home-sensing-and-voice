import asyncio
import unittest
from pathlib import Path

from handoff import Envelope, MockPeer, schema
from pydantic import ValidationError
from recall import Access

USER = Access("demo", "reader", ("reader",), True)


class HandoffTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = 900
        self.peer = MockPeer(clock=lambda: self.now)
        self.request = self.peer.prepare(USER, "send_delay")

    async def test_lost_acknowledgement_does_not_duplicate(self):
        self.peer.approve(USER, self.request, confirmed=True)
        self.peer.ack_ready.clear()
        with self.assertRaises(TimeoutError):
            await self.peer.submit(USER, self.request, timeout=0.01)
        self.assertEqual(self.peer.status(USER, self.request), "accepted")
        self.peer.ack_ready.set()
        self.assertEqual((await self.peer.submit(USER, self.request)).state, "accepted")
        self.assertEqual(self.peer.complete(self.request), "simulated")
        self.assertEqual(
            (await self.peer.submit(USER, self.request)).state, "simulated"
        )
        self.assertEqual(self.peer.complete(self.request), "simulated")
        self.assertEqual(self.peer.simulations, [self.request.id])

    async def test_explicit_approval_bound_to_the_request(self):
        for approval in [False, "yes", 1, None]:
            with self.assertRaises(PermissionError):
                self.peer.approve(USER, self.request, confirmed=approval)
        with self.assertRaises(PermissionError):
            await self.peer.submit(USER, self.request)
        self.peer.approve(USER, self.request, confirmed=True)
        for other in [
            self.request.model_copy(update={"action": "send_arrival"}),
            self.peer.prepare(USER, "send_delay"),
        ]:
            with self.assertRaises(PermissionError):
                await self.peer.submit(USER, other)
        self.assertEqual(self.peer.simulations, [])

    async def test_replay_after_restart_has_no_authority(self):
        self.peer.approve(USER, self.request, confirmed=True)
        with self.assertRaises(PermissionError):
            await MockPeer().submit(USER, self.request)

    async def test_status_and_cancel_are_also_scoped(self):
        for viewer in (
            Access("demo"),
            Access("demo", None, ("reader",), True),
            Access("demo", "other", ("other",), True),
            Access("another", "reader", ("reader",), True),
        ):
            with self.assertRaises(PermissionError):
                self.peer.status(viewer, self.request)
            with self.assertRaises(PermissionError):
                self.peer.cancel(viewer, self.request)
            with self.assertRaises(PermissionError):
                self.peer.approve(viewer, self.request, confirmed=True)
            with self.assertRaises(PermissionError):
                await self.peer.submit(viewer, self.request)

    async def test_cancellation_wins_before_completion(self):
        self.peer.approve(USER, self.request, confirmed=True)
        await self.peer.submit(USER, self.request)
        self.assertEqual(self.peer.cancel(USER, self.request), "cancelled")
        self.assertEqual(self.peer.complete(self.request), "cancelled")
        self.assertEqual(
            (await self.peer.submit(USER, self.request)).state, "cancelled"
        )
        self.assertFalse(self.peer.simulations)

    async def test_expiry_before_execution_and_late_approval(self):
        self.peer.approve(USER, self.request, confirmed=True)
        await self.peer.submit(USER, self.request)
        self.now += 60
        self.assertEqual(self.peer.complete(self.request), "expired")
        with self.assertRaises(PermissionError):
            self.peer.approve(USER, self.request, confirmed=True)
        self.assertFalse(self.peer.simulations)

    async def test_no_extra_context_or_identifiers(self):
        data = self.request.model_dump()
        self.assertEqual(set(data), {"version", "action", "id"})
        self.assertNotIn("reader", self.request.model_dump_json())
        for addition in [
            {"transcript": "hello"},
            {"action": "unlock"},
            {"approved": True},
            {"id": "caller-chosen"},
        ]:
            with self.assertRaises(ValidationError):
                Envelope.model_validate(data | addition)

    async def test_parallel_retries_and_late_cancel(self):
        request = self.peer.prepare(USER, "suggest_music")
        acks = await asyncio.gather(
            *(self.peer.submit(USER, request) for _ in range(8))
        )
        self.assertEqual(len({ack.id for ack in acks}), 1)
        self.assertEqual(self.peer.complete(request), "simulated")
        self.assertEqual(self.peer.cancel(USER, request), "simulated")
        self.assertEqual(self.peer.simulations, [request.id])

    def test_published_schema(self):
        path = Path(__file__).resolve().parents[2] / "contracts/v1/handoff.schema.json"
        self.assertEqual(schema(), path.read_text())

    async def test_approval_does_not_complete_without_acceptance(self):
        self.peer.approve(USER, self.request, confirmed=True)
        self.assertEqual(self.peer.complete(self.request), "approved")
        self.assertFalse(self.peer.simulations)
        parsed = Envelope.model_validate_json(self.request.model_dump_json())
        self.assertEqual((await self.peer.submit(USER, parsed)).state, "accepted")
