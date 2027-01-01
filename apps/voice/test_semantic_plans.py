"""Agreement over final paired speech, structural execution and no escalation."""

import unittest
from unittest.mock import patch
import effect_review
import room_program
import home_tools
from test_effect_review import make, submit, proposal, LIGHT, OPEN


def rig(words, decision="MATCH"):
    tools, _ = make(decision, words)
    tools.enable_position()
    tools.enable_handoff()
    tools.enable_movie_levels()
    tools.enable_film()
    tools.enable_effect_review(tools.effect_review)
    return tools


class PlanTests(unittest.IsolatedAsyncioTestCase):
    async def test_explicit_origin_can_only_restrict_a_commissioned_route(self):
        for program in (False, True):
            t = rig("Bring up PlayStation in place of my Xbox.")
            src = dict(action="start", source="ps5", from_source="xbox")
            items = [dict(src, kind="viewing")]
            name, args = (
                ("room_program", {"steps": items})
                if program
                else ("viewing_session", src)
            )
            with patch.object(home_tools, "viewing_effect", side_effect=AssertionError):
                await submit(t, proposal(name, args))
            packet = t.effect_review.await_args.args[0]["proposals"][0]
            self.assertEqual(packet, {"tool": name, "arguments": args})
            out = dict(action="start", source="ps5", _from="xbox")
            if program:
                t._exchange.assert_awaited_once_with(
                    "room_prepare",
                    dict(steps=[dict(out, kind="viewing")]),
                    "room_prepare",
                )
            else:
                self.assertEqual(
                    t._exchange.await_args.args[:2], ("viewing_session", out)
                )

    async def test_viewing_end_is_last_or_nothing_runs(self):
        shutdown = dict(kind="viewing", action="end", source="xbox")
        for steps in ([LIGHT, shutdown], [shutdown, LIGHT]):
            t = rig(
                "I've finished with my Xbox. Light this place up and put everything away."
            )
            await submit(t, proposal("room_program", {"steps": steps}))
            if steps[-1] is shutdown:
                t._exchange.assert_awaited_once_with(
                    "room_prepare", {"steps": steps}, "room_prepare"
                )
            else:
                t._exchange.assert_not_awaited()

    async def test_no_automatic_deployment_missing_sources_or_private_inputs(self):
        for name, args in [
            ("television", dict(action="wake")),
            ("viewing_session", dict(action="start", source="current")),
            ("viewing_session", dict(action="start", source="xbox", _from="ps5")),
            (
                "viewing_session",
                dict(action="start", source="xbox", from_source="xbox"),
            ),
            ("viewing_session", dict(action="end", source="ps5", from_source="xbox")),
            ("viewing_session", dict(action="end")),
            ("viewing_session", dict(action="status", from_source="ps5")),
            ("room_program", dict(steps=[dict(LIGHT, from_source="ps5")])),
            (
                "room_program",
                dict(
                    steps=[
                        dict(kind="viewing", action="end", room="Remote", source="xbox")
                    ]
                ),
            ),
            (
                "room_program",
                dict(steps=[dict(kind="viewing", action="end", source="switch")]),
            ),
            (
                "room_program",
                dict(
                    steps=[
                        dict(
                            kind="viewing", action="end", source="xbox", when="playing"
                        )
                    ]
                ),
            ),
        ]:
            with self.subTest(name=name, args=args):
                t = rig("Turn on the Xbox.")
                (row,) = await submit(t, proposal(name, args))
                self.assertFalse(row.get("dispatched"))
                t._exchange.assert_not_awaited()

    async def test_no_dynamic_source_fields_on_uncommissioned_devices(self):
        t, _ = make()
        self.assertNotIn("from_source", str(t.specs))
        t.enable_effect_review(t.effect_review)
        self.assertIn("from_source", str(t.specs))
        other, _ = make()
        self.assertNotIn("from_source", str(other.specs))
        other.startup = False
        other.enable_effect_review(other.effect_review)
        self.assertNotIn("from_source", str(other.specs))
        (row,) = await submit(
            other, proposal("viewing_session", dict(action="start", source="ps5"))
        )
        self.assertFalse(row.get("dispatched"))
        other._exchange.assert_not_awaited()

    async def test_only_an_actual_refusal_or_read_can_change_the_prompt(self):
        from live import Turn
        from live_session import generate
        from test_live import Provider
        from test_paired_tools import call

        for decision in ("MATCH", "READ", "CLARIFY"):
            t = rig("Put Orbit on this TV.", decision)
            audio = Turn(1, True, False)
            peer = Provider()
            peer.done([call("television", args=OPEN)])
            if decision == "READ":
                peer.done([call("find_tv_app", args={"app": "Orbit"}, tag="other")])
            peer.delta()
            peer.done()
            await generate(peer, {}, audio.offer, audio.mark, tools=t)
            prompts = [
                e["response"] for e in peer.sent if e.get("type") == "response.create"
            ]
            self.assertIn(effect_review.PLAN_RULES, prompts[0]["instructions"])
            self.assertNotIn(effect_review.RETRY_RULES, prompts[0]["instructions"])
            self.assertNotIn(effect_review.REFUSED_RULES, prompts[0]["instructions"])
            self.assertEqual(prompts[0]["tool_choice"], "auto")
            self.assertEqual(
                effect_review.RETRY_RULES in prompts[1]["instructions"],
                decision == "READ",
            )
            self.assertEqual(
                effect_review.REFUSED_RULES in prompts[1]["instructions"],
                decision == "CLARIFY",
            )

    async def test_repeatable_label_cannot_expand_permissions(self):
        for name, args in [
            ("movie_night", {"action": "start"}),
            ("tv_position", {"action": "restart"}),
            ("viewing_session", {"action": "end", "source": "apple_tv"}),
            ("room_program", {"steps": [LIGHT]}),
            ("television", {"action": "pause", "room": "Office"}),
            ("home_control", {"steps": [dict(LIGHT, room="Office")]}),
        ]:
            with self.subTest(name=name):
                t = rig("Make a change.", "SELF_CONTAINED")
                (row,) = await submit(t, proposal(name, args))
                self.assertFalse(row["dispatched"])
                t._exchange.assert_not_awaited()

    def test_novel_wording_needs_live_assessment_and_independent_receipt(self):
        import tempfile
        from pathlib import Path
        from room_skills import Learning, Lesson, caption
        from test_room_skills import record, AREA, OFF

        words = "Las luces de esta sala, apágalas."
        data = record(text=words)
        query = caption(data)
        book = Learning(
            Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        )
        lesson = Lesson.from_check(data, AREA, [OFF.operation()])
        self.assertIsNotNone(lesson)
        self.assertIsNone(book.observe(data, lesson=dict(lesson.__dict__)))
        self.assertIsNone(book.observe(record(text=words + " Not now."), lesson=lesson))
        self.assertIsNone(
            book.observe(record(text=words, turn="2" * 16), lesson=lesson)
        )
        self.assertIsNone(book.observe(dict(data, failure="lost"), lesson=lesson))
        self.assertIsNone(book.observe(dict(data, outcome="uncertain"), lesson=lesson))
        self.assertIsNone(book.observe(dict(data, calls=[]), lesson=lesson))
        self.assertIsNone(
            book.observe(
                dict(data, followup=True, followup_decision="KEEP"), lesson=lesson
            )
        )
        invalid = record(text=words)
        invalid["calls"][0]["result"]["status"] = "partial"
        self.assertIsNone(book.observe(invalid, lesson=lesson))
        self.assertIsNone(book.match(AREA, query, semantic=True))
        self.assertEqual(book.observe(data, lesson=lesson), OFF.id)
        self.assertEqual(book.match(AREA, query, semantic=True).plan, OFF)
        for use in ["pause", "resume", "forget"]:
            book.change(OFF.id, dict(action=use))
            self.assertEqual(
                book.match(AREA, query, semantic=True) is not None, use == "resume"
            )
        book.observe(record(turn="4" * 16))
        self.assertIsNone(book.match(AREA, query, semantic=True))

    def test_ambiguous_bindings_and_corrections_stop_alias_reuse(self):
        import tempfile
        from pathlib import Path
        from room_skills import Learning, Lesson, caption
        from test_room_skills import record, AREA, OFF, SHADE

        words = "Cambia el ambiente de mi habitación."
        book = Learning(
            Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        )
        query = caption(record(text=words))
        for n, p in enumerate((OFF, SHADE), 1):
            data = record(p, words, str(n) * 16)
            book.observe(data, lesson=Lesson.from_check(data, AREA, [p.operation()]))
        self.assertIsNone(book.match(AREA, query, semantic=True))
        data = record(OFF, "La luz apagada, por favor.", "4" * 16)
        book.observe(data, lesson=Lesson.from_check(data, AREA, [OFF.operation()]))
        self.assertIsNotNone(book.match(AREA, caption(data), semantic=True))
        book.flag(OFF.id, "correction")
        self.assertIsNone(book.match(AREA, caption(data), semantic=True))

    async def test_paraphrases_reach_only_the_proposed_operation(self):
        # Model decisions supplied, never fixtures for a production matcher.
        for words, name, args in EXAMPLES:
            with self.subTest(name=name, args=args):
                t = rig(words)
                with (
                    patch.object(home_tools, "bind_movie", side_effect=AssertionError),
                    patch.object(
                        home_tools, "position_request", side_effect=AssertionError
                    ),
                    patch.object(
                        room_program, "compatible", side_effect=AssertionError
                    ),
                ):
                    (result,) = await submit(t, proposal(name, args))
                self.assertEqual(result["status"], "ok")
                t.effect_review.assert_awaited_once()
                t._exchange.assert_awaited_once()
                self.assertEqual(t._exchange.await_args.args[:2], (name, args))

    async def test_invalid_and_excess_slots_even_with_agreement(self):
        for name, actions in (
            (
                "tv_position",
                [
                    dict(action="forward"),
                    dict(action="back", seconds=0),
                    dict(action="back", seconds=86400),
                    dict(action="restart", seconds=90),
                    dict(action="next_episode", room="Other"),
                    dict(action="move_movie", seconds=400),
                ],
            ),
            (
                "movie_night",
                [
                    dict(action="break", dim=9),
                    dict(action="restore", title="Orbit"),
                    dict(action="start", dim=0),
                    dict(action="start", volume=66),
                    dict(action="start", app="App Store"),
                    dict(action="start", year=2004),
                    dict(action="start", title="Invented"),
                ],
            ),
        ):
            for args in actions:
                with self.subTest(name=name, args=args):
                    t = rig("Set up the cinema.")
                    (row,) = await submit(t, proposal(name, args))
                    self.assertIs(row.get("dispatched"), False)
                    t._exchange.assert_not_awaited()
                    t.video.perform.assert_not_awaited()

    async def test_action_or_context_drift_cannot_consume_review(self):
        for change in (
            "room",
            "trace",
            "caption",
            "turn",
            "args",
            "type",
            "pair",
            "web",
            "status",
            "source",
        ):
            with self.subTest(change=change):
                t = rig("Switch the player to Orbit.")
                args = dict(OPEN)
                a = await effect_review.check(t, [("television", args)])
                self.assertIsInstance(a, effect_review.Agreement)
                if change == "room":
                    t.area = "Elsewhere"
                if change == "trace":
                    t.turn.trace = rig("Switch the player to Orbit.").turn.trace
                if change == "turn":
                    t.turn = rig("Switch the player to Orbit.").turn
                if change == "caption":
                    t.turn.trace.data["user"]["text"] = "Wait."
                if change == "args":
                    args["app"] = "Other"
                if change == "type":
                    a = True
                if change == "pair":
                    t.turn.paired.clear()
                if change == "web":
                    t.looked_on_web = True
                if change == "status":
                    t.turn.finished.set()
                if change == "source":
                    t.turn.trace.data["user"]["source"] = "stale"
                row = await t.invoke("television", args, agreement=a)
                self.assertFalse(row["dispatched"])
                t._exchange.assert_not_awaited()

    async def test_agreement_does_not_authorize_two_operations_or_a_missing_check(self):
        t = rig("Open Orbit.")
        a = await effect_review.check(t, [("television", OPEN)])
        await t.invoke("television", OPEN, agreement=a)
        self.assertFalse(
            (await t.invoke("television", OPEN, agreement=a))["dispatched"]
        )
        t._exchange.assert_awaited_once()
        other = rig("Open Orbit.")
        self.assertFalse((await other.invoke("television", OPEN))["dispatched"])
        other._exchange.assert_not_awaited()

    async def test_dropped_clause_stops_preparation_for_program_or_batch(self):
        p = proposal("home_control", {"steps": [LIGHT]}, "b")
        v = proposal("television", {"action": "pause"}, "c")
        for calls in [
            [proposal("room_program", {"steps": [LIGHT]})],
            [v, p],
            [p, v],
            [proposal("tv_position", dict(action="back", seconds=50))],
            [proposal("movie_night", dict(action="break"))],
        ]:
            t = rig("Only do this if the children have left.", "PARTIAL")
            results = await submit(t, *calls)
            self.assertTrue(all(r.get("dispatched") is False for r in results))
            t.effect_review.assert_awaited_once()
            t._exchange.assert_not_awaited()
            self.assertTrue(t.used)
            self.assertEqual(
                len(t.effect_review.await_args.args[0]["proposals"]), len(calls)
            )

    async def test_conditional_program_compiles_its_actual_steps_only(self):
        t = rig("If we're still playing, give the lamps three points more.")
        t._exchange.return_value = {
            "status": "prepared",
            "facts": {"playback": "paused"},
        }
        steps = [dict(kind="light", action="adjust", value=3, when="playing")]
        # Adjust forbids a condition at the device layer. No agent overrides that.
        (row,) = await submit(t, proposal("room_program", {"steps": steps}))
        self.assertEqual(row["status"], "invalid")
        t._exchange.assert_not_awaited()
        t = rig("If the player is going, lights up here, please.")
        t._exchange.return_value = {
            "status": "prepared",
            "facts": {"playback": "paused"},
        }
        steps = [dict(LIGHT, when="playing")]
        with (
            patch.object(room_program, "compatible", side_effect=AssertionError),
            patch.object(room_program, "movie_batch", side_effect=AssertionError),
        ):
            (row,) = await submit(t, proposal("room_program", {"steps": steps}))
        self.assertEqual(row["status"], "skipped")
        t._exchange.assert_awaited_once_with(
            "room_prepare", {"steps": steps}, "room_prepare"
        )

    async def test_receiver_directions_are_exact_in_a_program(self):
        t = rig("Bring the sound down to forty and open Orbit.")
        steps = [
            dict(kind="tv_volume", action="lower_to", value=40, room="here"),
            dict(OPEN, kind="television", room="here"),
        ]
        with patch.object(t, "volume_direction", side_effect=AssertionError):
            await submit(t, proposal("room_program", {"steps": steps}))
        t._exchange.assert_awaited_once_with(
            "room_prepare", {"steps": steps}, "room_prepare"
        )

    async def test_only_reviewed_plan_is_used_no_automatic_movie_expansion(self):
        t = rig("Play the film Movie Night.")
        app = proposal("video", dict(action="play_title", query="Movie Night"))
        with (
            patch.object(home_tools, "named_setup_intent", side_effect=AssertionError),
            patch.object(home_tools, "transfer_intent", side_effect=AssertionError),
        ):
            await submit(t, app)
        self.assertEqual(
            t.video.perform.await_args.args[0],
            dict(action="play_title", query="Movie Night", room="here"),
        )
        t._exchange.assert_not_awaited()

    async def test_exact_handoff_still_needs_two_approved_players(self):
        t = rig("Let me pick up this movie over on the other TV.")
        t.handoff = False
        (row,) = await submit(t, proposal("tv_position", dict(action="move_movie")))
        self.assertEqual(row["status"], "not_configured")
        t._exchange.assert_not_awaited()

    async def test_no_language_service_keeps_the_conservative_legacy_path(self):
        t = rig("An ambiguous fragment.")
        t.effect_review = None
        (row,) = await submit(t, proposal("movie_night", dict(action="start")))
        self.assertFalse(row["dispatched"])
        t._exchange.assert_not_awaited()

    async def test_capability_limits_are_unchanged(self):
        t = rig("Set up my movie night with a volume of 42.")
        t.movie_levels = False
        (row,) = await submit(
            t, proposal("movie_night", dict(action="start", volume=42))
        )
        self.assertEqual(row["status"], "not_configured")
        t._exchange.assert_not_awaited()


EXAMPLES = [
    [
        "Put us back about a minute and a half in the movie.",
        "tv_position",
        {"action": "back", "seconds": 90},
    ],
    [
        "Rebobina la película exactamente cuarenta y cinco segundos, por favor.",
        "tv_position",
        {"action": "back", "seconds": 45},
    ],
    [
        "Reprends le film au tout début, s'il te plaît.",
        "tv_position",
        {"action": "restart"},
    ],
    [
        "Would you set up movie night for us with the lights no higher than twelve percent?",
        "movie_night",
        {"action": "start", "dim": 12},
    ],
    [
        "I’d love the full movie-night setup, with Orbit on the screen and volume at forty.",
        "movie_night",
        {"action": "start", "app": "Orbit", "volume": 40},
    ],
    [
        "Let's take an intermission. Pause the movie and bring back our pre-film lighting.",
        "movie_night",
        {"action": "break"},
    ],
    [
        "The intermission is over. Resume our movie night.",
        "movie_night",
        {"action": "resume"},
    ],
    [
        "Would you kindly return the lights to how they were before our movie?",
        "movie_night",
        {"action": "restore"},
    ],
    [
        "Get the home cinema ready including the screen, movie volume and lights, and open Orbit.",
        "movie_night",
        {"action": "start", "app": "Orbit"},
    ],
    [
        "I'd like the next episode on this TV please.",
        "tv_position",
        {"action": "next_episode"},
    ],
    [
        "I'm missing what they're saying. Go back three quarters of a minute.",
        "tv_position",
        {"action": "back", "seconds": 45},
    ],
]
