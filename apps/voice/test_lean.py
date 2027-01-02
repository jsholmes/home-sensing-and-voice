"""Bridge-only movie setup and plan regression tests. Synthetic speakers and receipts."""

import json
import tempfile
import unittest
from pathlib import Path

import effect_review as review
from room_skills import Learning, Lesson, caption
from test_effect_review import LIGHT, proposal, submit
from test_room_skills import AREA, OFF, SHADE, record
from test_typed_effects import rig


class Cinema(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_does_not_wait_for_an_independent_model(self):
        for words in (
            "Cancel the movie setup.",
            "Never mind, stop setting up the movie.",
            "Hey Jarvis, abort movie night setup please.",
        ):
            with self.subTest(words=words):
                t = rig(words)
                t.effect_review.side_effect = OSError("review unavailable")
                t._exchange.return_value = {"status": "ok", "phase": "cancelling"}
                args = {"action": "cancel"}
                (row,) = await submit(t, proposal("movie_night", args))
                t.effect_review.assert_not_awaited()
                t._exchange.assert_awaited_once_with(
                    "movie_night", args, "movie_cancel"
                )
                self.assertEqual(row["phase"], "cancelling")
                self.assertEqual(t.movie_ack, "Stopping setup.")
                await submit(t, proposal("movie_night", args))
                self.assertEqual(t._exchange.await_count, 1)

    async def test_cancel_cannot_carry_other_effects_or_escape_turn_guards(self):
        cancel = proposal("movie_night", {"action": "cancel"})
        for case in (
            "incomplete",
            "other_origin",
            "unpaired",
            "finished",
            "searched",
            "mixed",
            "web",
            "extra",
            "negation",
            "other_room",
            "pause",
        ):
            words = {
                "negation": "Don't cancel movie setup.",
                "other_room": "Cancel movie setup in the den.",
                "pause": "Stop the movie.",
            }.get(case, "Cancel movie setup.")
            t = rig(words, "DENY")
            calls = [cancel]
            if case == "incomplete":
                t.turn.trace.data["user"]["state"] = "partial"
            if case == "other_origin":
                t.turn.trace.data["user"]["source"] = "retry"
            if case == "unpaired":
                t.turn.paired.clear()
            if case == "finished":
                t.turn.finished.set()
            if case == "searched":
                t.searched = True
            if case == "web":
                t.looked_on_web = True
            if case == "extra":
                calls = [proposal("movie_night", dict(action="cancel", volume=62))]
            if case == "mixed":
                calls.append(proposal("home_control", dict(steps=[LIGHT]), "b"))
            with self.subTest(case=case):
                await submit(t, *calls)
                t._exchange.assert_not_awaited()

    async def test_reviewed_batch_normalizes_effects_but_preserves_owners(self):
        for av in (
            dict(action="end", source="apple_tv"),
            dict(action="start", source="xbox"),
        ):
            for viewing_first in (True, False):
                t = rig("Raise the lights and change the theater.")
                calls = [
                    proposal("home_control", dict(steps=[LIGHT]), "l"),
                    proposal("viewing_session", av, "v"),
                ]
                if viewing_first:
                    calls.reverse()
                viewing = dict(av, kind="viewing")
                t._exchange.side_effect = [
                    dict(status="prepared", facts={}),
                    dict(
                        status="sent",
                        steps=[
                            dict(LIGHT, targets=2, confirmed=2, status="ok"),
                            dict(viewing, status="sent"),
                        ],
                    ),
                ]
                results = await submit(t, *calls)
                self.assertEqual(t._exchange.await_count, 2)
                self.assertEqual(
                    t._exchange.await_args_list[0].args[1], dict(steps=[LIGHT, viewing])
                )
                self.assertEqual(
                    [r.get("kind") for r in results],
                    ["viewing", "light"] if viewing_first else ["light", "viewing"],
                )
                self.assertEqual(
                    [
                        p["tool"]
                        for p in t.effect_review.await_args.args[0]["proposals"]
                    ],
                    [c["name"] for c in calls],
                )

    async def test_order_is_not_invented_for_an_explicit_sequence(self):
        av = dict(action="end", source="apple_tv")
        for decision, calls in [
            (
                "PARTIAL",
                [
                    proposal("viewing_session", av),
                    proposal("home_control", dict(steps=[LIGHT]), "b"),
                ],
            ),
            (
                "MATCH",
                [
                    proposal(
                        "room_program", dict(steps=[dict(av, kind="viewing"), LIGHT])
                    )
                ],
            ),
        ]:
            t = rig("Put away the TV, then turn on the lights.", decision)
            await submit(t, *calls)
            t._exchange.assert_not_awaited()

    async def test_recover_status_only_in_the_requested_domain(self):
        for name, args in (
            ("television", dict(action="pause")),
            ("viewing_session", dict(action="start", source="xbox")),
            ("movie_night", dict(action="start")),
        ):
            with self.subTest(name=name):
                t = rig("What is the status?", "READ")
                original = json.dumps(t.specs)
                await submit(t, proposal(name, args))
                t._exchange.assert_not_awaited()
                offered = review.read_tools(t.specs, t.read_scope)
                self.assertEqual(
                    [
                        s["parameters"]["properties"]["action"]["enum"]
                        for s in offered
                        if s["name"] == name
                    ],
                    [["status"]],
                )
                self.assertEqual(json.dumps(t.specs), original)
                (row,) = await submit(t, proposal(name, dict(action="status")))
                self.assertEqual(row["status"], "ok")
                await submit(t, proposal(name, args))
                t._exchange.assert_awaited_once()
                t.effect_review.assert_awaited_once()

    async def test_persistent_writes_are_never_substitutes_for_missing_capabilities(
        self,
    ):
        for words, name, args in (
            (
                "Send me an alert to put away the projector.",
                "timer",
                dict(action="start", name="projector", seconds=900),
            ),
            ("Order more milk online.", "shopping", dict(action="add", item="milk")),
        ):
            t = rig(words, "DENY")
            await submit(t, proposal(name, args))
            t.effect_review.assert_awaited_once()
            t._exchange.assert_not_awaited()
        for words, name, args in (
            (
                "Add lemons to the shopping list.",
                "shopping",
                dict(action="add", item="lemons"),
            ),
            (
                "Add a minute to my nap timer.",
                "timer",
                dict(action="add", seconds=60, name="nap"),
            ),
        ):
            t = rig(words)
            await submit(t, proposal(name, args))
            t.effect_review.assert_awaited_once()
            self.assertEqual(t._exchange.await_args.args[:2], (name, args))

    def test_contracts_stay_with_their_own_tools(self):
        t = rig("A question.")
        other = rig("A question.", sources=False, scoped=False)
        self.assertNotIn(
            "Fade out with seconds",
            next(s["description"] for s in other.specs if s["name"] == "room_lighting"),
        )
        before = json.dumps(t.specs)
        t.enable_effect_review(t.effect_review)
        self.assertEqual(before, json.dumps(t.specs))
        self.assertNotIn("play_title", review.planning_rules(t))
        directions = review.request(
            dict(
                utterance="A question.",
                room="Cinema",
                proposals=[dict(tool="home_control", arguments=dict(steps=[LIGHT]))],
            )
        )["instructions"]
        self.assertIn(review.CONTRACTS["home_control"], directions)
        self.assertNotIn(review.CONTRACTS["movie_night"], directions)
        self.assertNotIn(review.DISPLAY_CONTRACT, directions)

    def test_relearn_changed_binding_only_after_fresh_verified_delivery(self):
        words = "Switch off these lights."
        book = Learning(
            Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        )

        def teach(plan, n, digest):
            data = record(plan, words, str(n) * 16)
            data["calls"][0]["result"]["_binding"] = digest * 64
            lesson = Lesson.from_check(data, AREA, [plan.operation()])
            self.assertEqual(book.observe(data, lesson=lesson), plan.id)

        query = caption(record(text=words))
        teach(OFF, 1, "a")
        initial = book.available(AREA)
        self.assertEqual(book.match(AREA, query, semantic=True).stamp, "a" * 64)
        teach(OFF, 2, "b")
        self.assertIsNone(book.resolve(AREA, query, initial, semantic=True))
        self.assertEqual(book.match(AREA, query, semantic=True).stamp, "b" * 64)
        teach(SHADE, 3, "c")
        teach(OFF, 4, "b")
        self.assertIsNone(book.match(AREA, query, semantic=True))
