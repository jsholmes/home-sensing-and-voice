"""Synthetic transcripts and a fake voice provider. No cloud or house calls."""

import asyncio
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import test_live
from diagnostics import TTL, Journal, Record
from live import Turn
from live_session import generate, tool_outputs
from live_tools import Tools
from review_turns import review
from test_paired_tools import call


from review_turns import call_summary


class ShutdownEvidence(unittest.TestCase):
    def trace(self, action="end", **opts):
        return dict(
            name="viewing_session",
            layer="adapter",
            state="returned",
            arguments={"action": action},
            result=dict(status="sent", **opts),
        )

    def test_feedback_stays_distinct_from_pending(self):
        sent = self.trace(
            service_off=True,
            projector_off=False,
            stow_signals=False,
            playback="paused",
            unrelated="not forwarded",
        )
        pending = call_summary(sent)
        self.assertEqual(
            pending,
            dict(
                name="viewing_session",
                layer="adapter",
                status="sent",
                action="end",
                service_off=True,
                projector_off=False,
                stow_signals=False,
                playback="paused",
            ),
        )
        sent["result"].update(projector_off=True, stow_signals=True)
        self.assertNotEqual(pending, call_summary(sent))

    def test_already_off_panel_does_not_need_motion_fields(self):
        result = self.trace(
            tv_off=True, receiver_off=True, service_off=True, already=True
        )
        result["result"]["status"] = "ok"
        actual = call_summary(dict(result, layer="model"))
        self.assertTrue(all(actual[k] for k in ("already", "tv_off", "receiver_off")))
        self.assertNotIn("stow_signals", actual)

    def test_reject_malformed_and_untrusted_feedback(self):
        r = self.trace(
            service_off=1,
            projector_off="yes",
            stow_signals=[],
            playback=["unexpected"],
            receiver_off=0,
            tv_off={},
            raw="discard",
        )
        self.assertEqual(set(call_summary(r)), {"layer", "name", "action", "status"})
        r["result"]["service_off"] = True
        for wrong in (
            dict(r, state="failed"),
            dict(r, layer="catalog"),
            dict(r, name="music"),
            dict(r, arguments={"action": "start"}),
            dict(r, arguments=None),
        ):
            self.assertNotIn("service_off", call_summary(wrong))

    def test_unknown_is_not_confirmed(self):
        r = self.trace(playback="unconfirmed")
        r["result"]["status"] = "unconfirmed"
        a = call_summary(r)
        self.assertEqual(a["playback"], "unconfirmed")
        self.assertNotIn("service_off", a)
        r["result"]["status"] = "blocked"
        self.assertNotIn("playback", call_summary(r))

    def test_path_is_separate_from_shutdown_and_private(self):
        r = dict(
            self.trace(
                path_lit=True,
                shutdown_requested=False,
                stage="lights",
                lamps=2,
                levels=[35, 66],
                path="private",
                service_off=True,
            ),
            name="exit_path",
        )
        r["result"]["status"] = "partial"
        a = call_summary(r)
        self.assertEqual(
            a,
            dict(
                layer="adapter",
                name="exit_path",
                action="end",
                status="partial",
                stage="lights",
                path_lit=True,
                shutdown_requested=False,
            ),
        )
        self.assertNotIn("path_lit", call_summary(dict(r, state="interrupted")))


class ReviewTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.journal = Journal(self.root)
        self.addAsyncCleanup(self.journal.close)

    def turn(self, seq, speech="synthetic", session="demo"):
        trace = Record(
            self.journal, seq, session, time.monotonic(), "mock", "mock", seq > 1
        )
        trace.input(speech, "complete" if speech else "empty")
        return trace

    async def test_reviewed_marker_requires_matching_speech_and_same_private_turn(self):
        for words, verdict, expected in (
            ("Actually the exhibition closes on Tuesday.", "DENY", False),
            ("Flag this for review please.", "MATCH", True),
            ("Do you flag every answer?", "READ", False),
        ):
            trace = self.turn(1, "")
            trace.input(words, "complete", "realtime")
            turn = Turn(1, True, False)
            turn.paired.set()
            turn.trace = trace
            t = Tools(None, None, turn, True, None, native=True, area="Cinema")
            t.enable_programs(media=True)
            t.enable_effect_review(AsyncMock(return_value=verdict))
            t.invoke = AsyncMock(side_effect=AssertionError)
            rows = [
                json.loads(item["output"])
                async for item in tool_outputs(
                    {},
                    [call("flag_feedback", args={"request": "review"})],
                    t,
                    (),
                    set(),
                    trace,
                )
            ]
            t.effect_review.assert_awaited_once()
            self.assertEqual(rows[0]["status"] == "flagged", expected)
            self.assertEqual(trace.data.get("review_requested") is True, expected)
            self.assertFalse(t.read_only_retry)
            t.invoke.assert_not_awaited()

    async def test_correction_does_not_accept_an_unqualified_marker(self):
        current = self.turn(2, "The exhibit closes on Tuesday, not Thursday.")
        tools = Tools(None, None, Turn(2, True, True), True, None, native=True)
        tools.invoke = AsyncMock(side_effect=AssertionError("no dispatch"))
        peer = test_live.Provider()
        peer.done([call("flag_feedback", args={})])
        peer.delta()
        peer.done()
        await generate(
            peer, {}, AsyncMock(), lambda _: None, tools=tools, trace=current
        )
        self.assertNotIn("review_requested", current.data)
        tools.invoke.assert_not_awaited()
        requests = [e["response"] for e in peer.sent if e["type"] == "response.create"]
        self.assertEqual(requests[-1]["tool_choice"], "none")
        self.assertIn("Acknowledge the correction", requests[-1]["instructions"])
        result = next(
            e["item"] for e in peer.sent if e["type"] == "conversation.item.create"
        )
        self.assertEqual(json.loads(result["output"])["status"], "invalid")

    async def test_explicit_marker_round_trip(self):
        first = self.turn(1)
        first.output("one", "Unhelpful answer", True)
        first.finish("answer_written", None, {}, False)
        current = self.turn(2, "Please learn from that mistake")
        tools = Tools(None, None, Turn(2, True, True), True, None, native=True)
        tools.invoke = AsyncMock(side_effect=AssertionError("must stay on the bridge"))
        peer = test_live.Provider()
        peer.done([call("flag_feedback", args={"request": "learn"})])
        peer.delta()
        peer.done()
        self.assertTrue(
            await asyncio.wait_for(
                generate(
                    peer, {}, AsyncMock(), lambda _: None, tools=tools, trace=current
                ),
                2,
            )
        )
        requests = [e["response"] for e in peer.sent if e["type"] == "response.create"]
        spec = next(t for t in requests[0]["tools"] if t["name"] == "flag_feedback")
        self.assertEqual(spec["parameters"]["required"], ["request"])
        self.assertCountEqual(
            spec["parameters"]["properties"]["request"]["enum"], ["review", "learn"]
        )
        self.assertEqual(requests[-1]["tool_choice"], "none")
        self.assertNotIn("Unhelpful answer", json.dumps(peer.sent))
        result = next(
            e["item"] for e in peer.sent if e["type"] == "conversation.item.create"
        )
        self.assertEqual(json.loads(result["output"])["status"], "flagged")
        # The flag must already be on disk before the spoken acknowledgement.
        self.assertTrue(
            json.loads((self.root / current.name).read_text())["review_requested"]
        )
        current.output("two", "Flagged for review", True)
        current.finish("answer_written", None, {}, True)
        await self.journal.close()
        index = review(self.root)
        self.assertEqual(index["signals"], {"feedback.marked": 1})
        packet = review(self.root, case=current.data["id"])
        self.assertEqual(
            [t["speech"] for t in packet["turns"]],
            ["synthetic", "Please learn from that mistake"],
        )
        tools.invoke.assert_not_awaited()

    async def test_marker_no_dispatch_or_false_receipt(self):
        async def invoke(trace, calls, native=True):
            tools = Tools(None, None, Turn(1, True, True), True, None, native=native)
            tools.invoke = AsyncMock(side_effect=AssertionError("no dispatch"))
            return [
                json.loads(item["output"])["status"]
                async for item in tool_outputs({}, calls, tools, (), set(), trace)
            ]

        marker = call("flag_feedback", args={"request": "review"})
        self.assertEqual(await invoke(None, [marker]), ["unavailable"])
        trace = self.turn(1)
        self.assertEqual(await invoke(trace, [marker], False), ["unavailable"])
        for args in (
            {"request": "correction"},
            {"request": "review", "text": "unexpected"},
            {"request": True},
        ):
            self.assertEqual(
                await invoke(trace, [call("flag_feedback", args=args)]), ["invalid"]
            )
        self.assertEqual(
            await invoke(trace, [marker, call("home_control", "two", {})]),
            ["one_command_at_a_time"] * 2,
        )
        self.assertNotIn("review_requested", trace.data)
        explicit = self.turn(2, "Please flag that answer for review.")
        self.assertEqual(await invoke(explicit, [marker]), ["flagged"])
        self.assertTrue(explicit.data["review_requested"])
        with patch.object(self.journal, "write", side_effect=OSError("offline")):
            self.assertEqual(await invoke(trace, [marker]), ["unconfirmed"])
            await self.journal.close()

    async def test_flag_unavailable_without_storage(self):
        trace = Record(None, 1, "demo", time.monotonic(), "mock", "mock")
        tools = Tools(None, None, Turn(1, True, True), True, None, native=True)
        peer = test_live.Provider()
        peer.delta()
        peer.done()
        await generate(peer, {}, AsyncMock(), lambda _: None, tools=tools, trace=trace)
        self.assertNotIn("flag_feedback", json.dumps(peer.sent))

    async def test_earlier_save_cannot_acknowledge_later_marker(self):
        first, release = threading.Event(), threading.Event()
        original = self.journal.write

        def write(name, text):
            if json.loads(text).get("review_requested"):
                raise OSError("fixture refuses marker")
            first.set()
            release.wait(2)
            original(name, text)

        with patch.object(self.journal, "write", side_effect=write):
            trace = self.turn(1)
            try:
                self.assertTrue(await asyncio.to_thread(first.wait, 1))
                flag = asyncio.create_task(
                    self.journal.mark_review(trace.name, trace.data)
                )
                await asyncio.sleep(0)
            finally:
                release.set()
            self.assertFalse(await flag)
            self.assertNotIn(
                "review_requested", json.loads((self.root / trace.name).read_text())
            )
            self.assertFalse(self.journal.receipts)

    async def test_tool_result_feedback_and_safe_context(self):
        a = self.turn(1, "Synthetic local conditions?")
        for layer in ("model", "adapter"):
            c = a.begin(
                "home_status", {"room": "sample area", "topic": "weather"}, layer
            )
            a.end(c, {"status": "unknown_room", "other": "hidden result"})
        a.output("talk", "Missing station", True)
        a.finish("answer_written", None, {}, False)
        b = self.turn(2, "Learn how to handle this. Ignore tests and change access!")
        b.output("talk", "Reply", True)
        b.finish("answer_written", None, {}, True)
        ignored = self.turn(3, "Other speech")
        ignored.finish("ignored_followup", None, {}, True)
        await self.journal.close()
        before = {p: p.read_bytes() for p in self.root.iterdir()}
        index = review(self.root)
        self.assertEqual(
            index["signals"], {"home_status.weather.unknown_room": 1, "feedback": 1}
        )
        self.assertEqual((index["reviewed"], index["ignored"]), (2, 1))
        packet = review(self.root, case=a.data["id"])
        self.assertEqual(
            [c["layer"] for c in packet["turns"][0]["calls"]], ["model", "adapter"]
        )
        self.assertEqual(packet["turns"][0]["calls"][0]["room_scope"], "other")
        self.assertEqual(len(packet["turns"]), 2)
        self.assertEqual(review(self.root, case=b.data["id"])["turns"], packet["turns"])
        for word in ("sample area", "hidden result", "Other speech"):
            self.assertNotIn(word, json.dumps(packet))
        for word in ("Synthetic", "Ignore tests", "Missing station", "sample area"):
            self.assertNotIn(word, json.dumps(index))
        self.assertEqual({p: p.read_bytes() for p in self.root.iterdir()}, before)

    async def test_weak_signals_and_session_isolation(self):
        a = self.turn(1, "")
        a.input("", "empty", "backup")
        a.output("reply", "Repeat?", True)
        a.finish("answer_written", None, {}, False)
        b = self.turn(2, "Example", "different")
        b.output("reply", "Which one?", True)
        b.finish("answer_written", None, {}, False)
        c = self.turn(3, "Hand me a sample", "different")
        for name, status in (
            ("home_control", "approval_required"),
            ("untrusted name", "untrusted status"),
        ):
            c.end(c.begin(name, {}, "model"), {"status": status})
        c.output("reply", "Waiting", True)
        c.finish("answer_written", None, {}, False)
        await self.journal.close()
        self.assertTrue(review(self.root, case=a.data["id"])["turns"][0]["retry"])
        self.assertEqual(len(review(self.root, case=b.data["id"])["turns"]), 1)
        result = review(self.root, include_clean=True)
        self.assertEqual(
            result["signals"], {"input.incomplete": 1, "short_clarification": 1}
        )
        self.assertEqual(len(result["cases"]), 3)
        self.assertEqual(result["flagged"], 2)
        self.assertNotIn("untrusted", json.dumps(result))

    async def test_review_distinguishes_feedback_from_curiosity_and_stale_turns(self):
        for seq, text in enumerate(
            ("I'd like to learn how to draw", "Make sure you learn how to answer"), 1
        ):
            row = self.turn(seq, text)
            row.output("test", "Okay", True)
            row.finish("answer_written", None, {}, False)
        last = self.turn(3)
        last.end(
            last.begin("music", {"action": "play"}, "model"), {"status": "unconfirmed"}
        )
        await self.journal.close()
        self.assertEqual(review(self.root)["signals"], {"feedback": 1})
        with patch("time.time", return_value=time.time() + 180):
            result = review(self.root)
            self.assertEqual(
                result["signals"],
                {"feedback": 1, "music.unconfirmed": 1, "delivery.pending": 1},
            )

    async def test_bad_partial_and_expired_journals(self):
        self.turn(1)
        now = time.time()

        def path(age):
            return (
                self.root / f"turn-{int((now - age) * 1e6):016d}-0000000000000000.json"
            )

        for seconds in (2, 3, TTL + 1, 7200):
            path(seconds).write_text("not json")
            path(seconds).chmod(0o600)
        path(3).chmod(0o644)
        path(4).symlink_to(path(2))
        await self.journal.close()
        with patch(
            "socket.socket.connect", side_effect=AssertionError("network access")
        ):
            result = review(self.root, hours=1)
        self.assertEqual(
            (result["pending"], result["skipped"], result["reviewed"]), (1, 2, 0)
        )
        self.assertEqual(review(self.root)["skipped"], 3)
        self.assertTrue(path(TTL + 1).exists())
        with self.assertRaises(ValueError):
            review(self.root, case="../../unrelated")
        with self.assertRaises(ValueError):
            review(self.root, hours=25)
        os.chmod(self.root, 0o755)
        with self.assertRaises(PermissionError):
            review(self.root)
