"""A checked plan describes all fields. Simulated calls only, no network."""

import copy
import json
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import effect_review as er
import home_tools as ht
import room_program as rp
import room_skills as rs
from test_combined import proposal
from test_effect_review import make, submit


def rig(words, decision="MATCH", *, sources=True, scoped=True):
    tools, events = make(decision, words)
    if sources:
        tools.enable_receiver()
    tools.enable_lighting()
    if scoped:
        tools.enable_scoped_lights()
    tools.enable_exit()
    tools.enable_movie_levels()
    tools.enable_effect_review(tools.effect_review)
    return tools


def disable_parsers():
    stack = ExitStack()
    for mod, functions in [
        (
            ht,
            (
                "lighting_effect",
                "receiver_request",
                "volume_preference",
                "path_request",
                "position_request",
                "path_intent",
                "lighting_request",
                "protects_lighting_request",
            ),
        ),
        (
            rp,
            (
                "music_modifiers",
                "control_words",
                "relative_climate_intent",
                "zone_delta",
                "compatible",
                "conflicts",
            ),
        ),
    ]:
        for method in functions:
            stack.enter_context(
                patch.object(mod, method, side_effect=AssertionError(method))
            )
    return stack


SOUND = ("Mute the PlayStation sound.", "tv_volume", dict(action="mute", source="ps5"))
OFF = (
    "Spare the office and den but put the rest of the lights out.",
    "room_lighting",
    dict(action="off_except", rooms=["Office", "Den"]),
)
FADE = (
    "Fade here to black over a minute and a half.",
    "room_lighting",
    dict(action="fade_out", seconds=90),
)
CLIMATE = (
    "Bump the temperature up a couple of degrees.",
    "home_control",
    dict(steps=[dict(kind="climate", room="here", action="raise_target", value=2)]),
)
MUSIC = (
    "Ease the lights back and start the music, only on a free speaker, at 14 percent.",
    "music",
    dict(action="play", room="here", dim=True, if_idle=True, volume=14),
)
STORE = (
    "Keep the movie level for Festival+ at sixty.",
    "movie_volume",
    dict(action="save", level=60, app="Festival+"),
)
PATH = (
    "Finish this film and light the bathroom path.",
    "exit_path",
    dict(action="end"),
)
CASES = (SOUND, OFF, FADE, CLIMATE, MUSIC, STORE, PATH)


class Contracts(unittest.IsolatedAsyncioTestCase):
    async def test_checked_languages_use_complete_parameters_not_a_grammar(self):
        with disable_parsers():
            for words, name, args in (
                *CASES,
                (
                    "Baja tres puntos el volumen del televisor.",
                    "tv_volume",
                    dict(action="down", value=3),
                ),
                (
                    "Take two points off the Xbox volume.",
                    "tv_volume",
                    dict(action="down", source="xbox", value=2),
                ),
                (
                    "Put me back to my earlier light levels.",
                    "room_lighting",
                    dict(action="undo"),
                ),
            ):
                with self.subTest(utterance=words):
                    t = rig(words)
                    (row,) = await submit(t, proposal(name, args, "c"))
                    t.effect_review.assert_awaited_once()
                    data = t.effect_review.await_args.args[0]
                    self.assertEqual(
                        data,
                        dict(
                            room="Cinema",
                            utterance=words,
                            proposals=[dict(tool=name, arguments=args)],
                        ),
                    )
                    self.assertEqual(row["status"], "ok")
                    self.assertTrue(t.used)
                    t._exchange.assert_awaited_once()
                    expected = dict(args, room="here") if name == "tv_volume" else args
                    self.assertEqual(t._exchange.await_args.args[:2], (name, expected))

    async def test_no_direct_skill_dispatch_with_only_a_stored_plan(self):
        with tempfile.TemporaryDirectory() as folder:
            t = rig("Set my TV volume to 45.")
            t.turn.trace.data["voice_area"] = "Cinema"
            t.learning = rs.Learning(Path(folder).resolve())
            skill = rs.Skill(
                rs.Plan.compose(
                    "Cinema", [rs.Part("tv_audio", "set", "Cinema", value=45)]
                ),
                "f" * 64,
                1,
            )
            self.assertEqual((await t.apply_skill(skill))["status"], "blocked")
            t._exchange.assert_not_awaited()

    async def test_success_is_not_in_itself_a_voice_shortcut(self):
        import test_room_skills as fixtures

        with tempfile.TemporaryDirectory() as folder:
            t = rig("Turn the lights off in this room.")
            t.learning = rs.Learning(Path(folder).resolve())
            await submit(
                t,
                proposal(
                    "home_control",
                    dict(steps=[dict(room="here", kind="light", action="off")]),
                    "r",
                ),
            )
            self.assertTrue(t.turn.trace.reviewed_for_learning)
            data = fixtures.record()
            with patch.object(rs.Plan, "matches", side_effect=AssertionError):
                self.assertIsNone(t.learning.observe(data, semantic=True))
            self.assertFalse(t.learning.report()["skills"])

    async def test_two_music_writes_are_blocked_even_on_a_configured_link(self):
        t = rig("Pause music and start it again.")
        rows = await submit(
            t,
            proposal("music", dict(action="pause"), "a"),
            proposal("music", dict(action="play"), "b"),
        )
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(r["dispatched"] is False for r in rows))
        t._exchange.assert_not_awaited()
        t.effect_review.assert_not_awaited()

    async def test_review_binds_each_domain_and_holds_on_unavailability(self):
        for words, name, args in CASES:
            for decision in ("DENY", "PARTIAL", "CLARIFY", "invalid"):
                t = rig(words, decision)
                (row,) = await submit(t, proposal(name, args, "c"))
                t._exchange.assert_not_awaited()
                self.assertFalse(row["dispatched"])
                self.assertTrue(t.used)
            t = rig(words)
            t.effect_review.side_effect = TimeoutError
            (row,) = await submit(t, proposal(name, args, "c"))
            self.assertEqual(row["status"], "review_unavailable")
            t._exchange.assert_not_awaited()
            t = rig(words)
            checked = await er.check(t, [(name, args)])
            t.turn.trace.data["user"]["text"] = "Changed"
            self.assertFalse(
                (await t.invoke(name, args, agreement=checked))["dispatched"]
            )
            t._exchange.assert_not_awaited()

    async def test_a_model_cannot_authorize_by_itself_or_redirect_after_review(self):
        for words, name, args in CASES:
            t = rig(words)
            self.assertFalse((await t.invoke(name, args))["dispatched"])
            t._exchange.assert_not_awaited()
            t = rig(words)
            checked = await er.check(t, [(name, args)])
            self.assertFalse(
                (await t.invoke(name, dict(args, room="Other"), agreement=checked))[
                    "dispatched"
                ]
            )
            t._exchange.assert_not_awaited()
            t = rig(words)
            t.turn.paired.clear()
            await submit(t, proposal(name, args, "s"))
            t._exchange.assert_not_awaited()

    async def test_shape_violations_fail_even_with_a_positive_verdict(self):
        for name, items in [
            (
                "room_lighting",
                [
                    dict(action="fade_out"),
                    dict(action="fade_out", seconds=0),
                    dict(action="fade_out", seconds=601),
                    dict(action="fade_out", seconds=1, room="Other"),
                    dict(action="off_except"),
                    dict(action="off_except", rooms=["Den", "den"]),
                    dict(
                        action="off_except",
                        rooms=["One", "Two", "Three", "Four", "Five"],
                    ),
                    dict(action="undo", name="Preset"),
                    dict(action="forget", room="Other"),
                ],
            ),
            (
                "tv_volume",
                [
                    dict(action="down", value=11),
                    dict(action="set", value=101),
                    dict(action="unmute", room="Den"),
                    dict(action="mute", value=0),
                    dict(action="movie", source="xbox"),
                    dict(action="set", value=23, source="current"),
                    dict(action="set"),
                    dict(action="down", source="host"),
                ],
            ),
            (
                "movie_volume",
                [
                    dict(action="save", app="Festival+"),
                    dict(action="save", level=60),
                    dict(action="forget", app="Festival+", level=55),
                ],
            ),
            (
                "music",
                [
                    dict(action="play", volume=51),
                    dict(action="play", dim=False),
                    dict(action="pause", if_idle=True),
                ],
            ),
        ]:
            for args in items:
                with self.subTest(args=args):
                    t = rig("A fictional request.")
                    await submit(t, proposal(name, args, "x"))
                    t._exchange.assert_not_awaited()

    async def test_partial_hardware_cannot_add_new_fields(self):
        for _, name, args in (FADE, SOUND):
            t = rig("Something.", sources=False, scoped=False)
            await submit(t, proposal(name, args, "x"))
            t._exchange.assert_not_awaited()
        for name in ("room_lighting", "tv_volume"):
            first = rig("First.")
            second = rig("Second.", sources=False, scoped=False)

            def props(t):
                return next(s for s in t.specs if s["name"] == name)["parameters"][
                    "properties"
                ]

            key = "source" if name == "tv_volume" else "seconds"
            self.assertIn(key, props(first))
            self.assertNotIn(key, props(second))

    async def test_receiver_single_path_does_not_change_the_program_route(self):
        t = rig("Xbox down by two and lights off.")
        args = dict(
            steps=[
                dict(kind="tv_volume", action="down", source="xbox", value=2),
                dict(kind="light", action="off"),
            ]
        )
        await submit(t, proposal("room_program", args, "v"))
        t._exchange.assert_not_awaited()
        for action, source, out in [
            ("mute", None, dict(action="mute", source="current", room="here")),
            ("down", "apple_tv", dict(action="down", room="here", value=2)),
            ("up", "game", dict(action="up", room="here", source="game", value=2)),
        ]:
            t = rig("Test request.")
            args = dict(action=action)
            if source:
                args["source"] = source
            await submit(t, proposal("tv_volume", args, "v"))
            self.assertEqual(t._exchange.await_args.args[1], out)

    async def test_one_recovery_is_read_only_in_the_original_domain(self):
        for (words, name, args), read, params in [
            (SOUND, "tv_volume", dict(action="status", source="ps5")),
            (MUSIC, "music", dict(action="status")),
            (STORE, "movie_volume", dict(action="list")),
            (PATH, "exit_path", dict(action="preview")),
            (
                OFF,
                "room_lighting",
                dict(action="preview_except", rooms=["Office", "Den"]),
            ),
            (CLIMATE, "home_status", dict(topic="climate", room="here")),
        ]:
            t = rig(words, "READ")
            before = copy.deepcopy(t.specs)
            await submit(t, proposal(name, args, "a"))
            t._exchange.assert_not_awaited()
            allowed = er.read_tools(t.specs, t.read_scope)
            self.assertEqual([s["name"] for s in allowed], [read])
            self.assertEqual(t.specs, before)
            await submit(t, proposal(read, params, "b"))
            self.assertTrue(t.used)
            t._exchange.assert_awaited_once()
            await submit(t, proposal(name, args, "c"))
            t._exchange.assert_awaited_once()
            for other, param in [(name, args), ("find_tv_app", dict(app="Other"))]:
                t = rig(words, "READ")
                await submit(t, proposal(name, args, "a"))
                await submit(t, proposal(other, param, "b"))
                t._exchange.assert_not_awaited()

    async def test_standalone_reads_do_not_wait_for_a_second_model(self):
        for name, args in [
            ("tv_volume", dict(action="status")),
            ("music", dict(action="status", room="here")),
            ("movie_volume", dict(action="list")),
            ("room_lighting", dict(action="preview", name="Evening")),
            ("room_lighting", dict(action="list")),
            ("exit_path", dict(action="preview")),
        ]:
            t = rig("A question.")
            await submit(t, proposal(name, args, "c"))
            t.effect_review.assert_not_awaited()
            t._exchange.assert_awaited_once()

    def test_schema_and_review_follow_the_effect_not_the_words(self):
        for words, name, args in CASES:
            data = er.request(
                dict(
                    utterance=words,
                    room="Cinema",
                    proposals=[dict(tool=name, arguments=args)],
                )
            )
            self.assertEqual(data["tools"], [])
            self.assertIn(er.CONTRACTS[name], data["instructions"])
            self.assertFalse(data["store"])
            self.assertNotIn(words, data["instructions"])
            self.assertEqual(json.loads(data["input"])["utterance"], words)
        with tempfile.TemporaryDirectory() as folder:
            book = rs.Learning(Path(folder).resolve())
            with patch.object(rs.Plan, "matches", side_effect=AssertionError):
                tv = rs.Skill(
                    rs.Plan.compose(
                        "Cinema", [rs.Part("tv_audio", "set", "Cinema", value=45)]
                    ),
                    "f" * 64,
                    1,
                )
                self.assertIsNone(
                    book.resolve(
                        "Cinema", "set the tv volume to 45", [tv], semantic=True
                    )
                )
        self.assertEqual(
            rs.lesson_operation(
                "Cinema", [("tv_volume", dict(action="set", value=50))]
            ),
            rs.lesson_operation(
                "Cinema", [("tv_volume", dict(action="set", value=50, room="Cinema"))]
            ),
        )
        self.assertIsNone(
            rs.lesson_operation("Cinema", [("tv_volume", dict(action="up", value=2))])
        )
