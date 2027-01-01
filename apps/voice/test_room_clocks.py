"""Simulated clocks and synthetic Assist slots. No alarms or network access."""

from types import SimpleNamespace as NS
from unittest.mock import patch, AsyncMock
import unittest

import test_viewing as theater
import room_program as rp
from fixture_house.home_assist import timer_result, timer_input
from fixture_house.home_model import Refusal


class LocalClocks(unittest.TestCase):
    def setUp(self):
        self.w = rp.Stopwatch()
        self.t = self.enterContext(patch("time.monotonic", return_value=1.0))

    def call(self, action, **kw):
        return self.w.call("Cinema", action, **kw)

    def test_pair_runs_independently_and_does_not_touch_other_room(self):
        r = self.call("start", name="Red", also="Blue")
        self.assertEqual([x["elapsed_seconds"] for x in r["watches"]], [0, 0])
        self.t.return_value = 8.0
        self.assertEqual(self.call("pause", name="red")["elapsed_seconds"], 7)
        self.t.return_value = 15.0
        r = self.call("list")
        self.assertEqual(
            {x["name"].lower(): x["elapsed_seconds"] for x in r["watches"]},
            {"red": 7, "blue": 14},
        )
        self.assertEqual(
            self.w.call("Library", "status", name="red")["status"], "not_started"
        )
        self.assertEqual(self.call("lap", name="blue")["lap_seconds"], 14)
        self.t.return_value = 17.1
        self.assertEqual(self.call("lap", name="BLUE")["lap_seconds"], 2.1)
        self.assertEqual(self.call("reset", name="Red")["state"], "reset")
        self.assertEqual(self.call("status", name="Red")["status"], "not_started")
        self.assertEqual(self.call("status", name="blue")["state"], "running")

    def test_duplicate_names_and_overflow_are_atomic(self):
        self.assertEqual(
            self.call("start", name="Blue", also="BLUE")["status"], "invalid"
        )
        self.call("start", name="tea")
        self.assertEqual(
            self.call("start", name="green", also="tea")["status"], "already_exists"
        )
        self.assertEqual(self.call("status", name="green")["status"], "not_started")
        for i in range(6):
            self.assertEqual(self.call("start", name=f"Pot {i}")["status"], "ok")
        self.assertEqual(
            self.call("start", name="amber", also="green")["status"], "limit"
        )
        self.assertEqual(len(self.call("list")["watches"]), 7)
        for n in ("", 123, False, "a" * 65, "tea; fake"):
            self.assertEqual(self.call("start", name=n)["status"], "invalid")

    def test_no_ambiguous_controls(self):
        self.call("start")
        self.call("start", name="simmer")
        self.assertEqual(self.call("stop")["status"], "need_name")
        self.assertEqual(self.call("reset")["status"], "need_name")
        self.assertEqual(self.call("list")["total"], 2)
        self.assertEqual(self.call("reset", name="simmer")["status"], "ok")
        self.assertEqual(self.call("status")["state"], "running")


class PairedClock(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.w = rp.Stopwatch()

    def tools(self, words):
        t = theater.Session.tools(self, words, enable=False)
        t.enable_programs(self.w, media=True)
        t._exchange = AsyncMock(return_value={"status": "ok"})
        return t

    async def test_both_named_starts_require_the_spoken_labels(self):
        t = self.tools("Start two stopwatches called Red and Blue.")
        r = await t.invoke(
            "stopwatch", {"action": "start", "name": "Red", "also": "Blue"}
        )
        self.assertEqual(r["total"], 2)
        t._exchange.assert_not_awaited()
        for words, args in (
            ("Stop the Red stopwatch.", dict(action="stop", name="Blue")),
            ("Stop the Red stopwatch.", dict(action="stop")),
            ("Start two stopwatches.", dict(action="start")),
            ("Do not stop the Red stopwatch.", dict(action="stop", name="Red")),
            ("Start a Green stopwatch in the Den.", dict(action="start", name="Green")),
            ("Start a ten minute timer.", dict(action="start")),
            ("Start the movie.", dict(action="stop", name="Red")),
        ):
            t = self.tools(words)
            self.assertNotEqual(
                (await t.invoke("stopwatch", args))["status"], "ok", words
            )
            t._exchange.assert_not_awaited()
        result = await self.tools("Pause the Red stopwatch.").invoke(
            "stopwatch", dict(action="pause", name="red")
        )
        self.assertEqual(result["state"], "stopped")
        self.assertTrue(self.w.rooms)

    async def test_recent_names_are_consumed_once_in_originating_room(self):
        msg = "Start two independent named stopwatches in here."
        out = await self.tools(msg).invoke("stopwatch", {"action": "prepare_pair"})
        self.assertFalse(out["started"])
        args = {"action": "start", "name": "red", "also": "blue"}
        self.assertEqual(
            self.w.call("Kitchen", follow_pair=True, **args)["status"],
            "need_explicit_request",
        )
        self.assertEqual(
            (await self.tools("Red and Blue.").invoke("stopwatch", args))["total"], 2
        )
        self.assertNotEqual(
            (await self.tools("Red and Blue.").invoke("stopwatch", args))["status"],
            "ok",
        )
        await self.tools(msg).invoke("stopwatch", {"action": "prepare_pair"})
        for key in self.w.pairs:
            self.w.pairs[key] -= 60
        expired = await self.tools("Tea and Rice.").invoke(
            "stopwatch", dict(action="start", name="tea", also="rice")
        )
        self.assertEqual(expired["status"], "need_explicit_request")

    async def test_reduce_unnecessary_room_scope_for_named_status(self):
        t = self.tools("What's left on the tea timer?")
        await t.invoke("timer", dict(action="status", scope="rooms"))
        self.assertEqual(
            t._exchange.await_args.args[1], dict(action="status", name="tea")
        )
        t = self.tools("How much is left on the tea timer?")
        await t.invoke("timer", dict(action="status", name="oven", scope="rooms"))
        t._exchange.assert_not_awaited()

    async def test_reset_only_the_explicit_unnamed_clock_and_keep_short_followups(self):
        await self.tools("Time me.").invoke("stopwatch", dict(action="start"))
        self.assertEqual(
            (await self.tools("Stop.").invoke("stopwatch", dict(action="stop")))[
                "state"
            ],
            "stopped",
        )
        await self.tools("Start the tea stopwatch.").invoke(
            "stopwatch", dict(action="start", name="tea")
        )
        self.assertEqual(
            (
                await self.tools("Reset the unnamed stopwatch.").invoke(
                    "stopwatch", dict(action="reset", name="unnamed")
                )
            )["state"],
            "reset",
        )
        r = await self.tools("List all my stopwatches.").invoke(
            "stopwatch", dict(action="list")
        )
        self.assertEqual([x["name"] for x in r["watches"]], ["tea"])
        self.assertFalse(r.get("already"))

    async def test_whole_house_is_a_read_only_scope(self):
        t = self.tools("Display all running timers in every room.")
        await t.invoke("timer", dict(action="status"))
        self.assertEqual(
            t._exchange.await_args.args[1], dict(action="status", scope="rooms")
        )
        for words, args in (
            ("Cancel all timers in every room.", dict(action="cancel")),
            ("What are my timers?", dict(action="status", scope="rooms")),
            ("Display all the timers in both rooms.", dict(action="pause")),
            (
                "How much is left on my tea timer?",
                dict(action="status", name="wrong", scope="rooms"),
            ),
        ):
            t = self.tools(words)
            await t.invoke("timer", args)
            t._exchange.assert_not_awaited()


class RoomCountdown(unittest.TestCase):
    def sample(self, rows):
        return NS(original=NS(speech_slots={"timers": rows}))

    def test_explicit_only_active_counts_and_no_device_ids(self):
        rows = [
            dict(
                name="tea", device_id="PRIVATE1", total_seconds_left=12, is_active=True
            ),
            dict(
                name="tea", device_id="PRIVATE2", total_seconds_left=14, is_active=False
            ),
            dict(
                name="corn", device_id="PRIVATE3", total_seconds_left=31, is_active=True
            ),
        ]
        data = self.sample(rows)
        out = timer_result(data, room_for={"PRIVATE1": "Study", "PRIVATE2": "Hall"}.get)
        self.assertEqual(out["running"], 2)
        self.assertEqual(out["timers"][0]["room"], "Study")
        self.assertEqual(out["timers"][-1]["room"], "Hall")
        self.assertNotIn("PRIVATE", str(out))
        self.assertNotIn("room", timer_result(data)["timers"][0])
        self.assertEqual(out["unlocated"], 1)
        self.assertEqual(out["total"], 3)

    def test_allow_only_plain_read_and_flag_malformed_or_partial(self):
        self.assertEqual(
            timer_input(dict(action="status", scope="rooms")), ("HassTimerStatus", {})
        )
        for extra in (
            dict(action="cancel"),
            dict(action="status", name="tea"),
            dict(action="status", seconds=0),
            dict(action="start", seconds=300),
            dict(action="pause"),
        ):
            with self.assertRaises(Refusal):
                timer_input(dict(extra, scope="rooms"))
        rows = [
            dict(name="corn", device_id="HIDDEN", total_seconds_left=20, is_active=True)
        ] * 18
        limited = timer_result(self.sample(rows), room_for=lambda x: None)
        self.assertEqual(limited["omitted"], 6)
        self.assertEqual(limited["running"], 18)
        self.assertEqual(len(limited["timers"]), 12)
        self.assertNotIn("HIDDEN", str(limited))
        for bad in (
            [None],
            ["private"],
            [dict(total_seconds_left=True, is_active=True)],
            {},
            None,
        ):
            self.assertEqual(
                timer_result(self.sample(bad), room_for=lambda x: None)["status"],
                "unconfirmed",
            )
