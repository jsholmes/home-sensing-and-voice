"""Offline paired sessions with a private per-application movie level."""

import json
import unittest

import test_lighting_memory as lights
import test_movie_night as films
import test_viewing as av
from test_combined import proposal
from fixture_house import movie_levels as levels

SAVE = dict(action="save", app="Netflix", level=56)
Q = "Remember 56 as my Netflix movie volume."
READ = dict(action="status", app="Netflix")
READ_Q = "What's my default volume for Netflix?"
FORGET = dict(action="forget", app="Netflix")


class Presets(unittest.IsolatedAsyncioTestCase):
    setUpRoom = films.Movie.setUpRoom
    turn = films.Movie.turn
    use_start = films.Movie.use_start
    pause = films.Movie.pause
    relative_setup = films.Movie.relative_setup
    receiver = films.Movie.receiver
    control = films.Movie.control
    send = films.Movie.send
    ready = films.Movie.ready
    level = films.Movie.level
    point_level = films.Movie.point_level
    status_read = films.Movie.status_read
    finish = films.Movie.finish

    def setUp(self):
        films.Movie.setUp(self)
        self.storage = lights.Store()
        self.house.movie_levels = levels.Preferences(self.storage)

    async def ask(self, words, args=films.START):
        return await films.Movie.ask(
            self, words, args, configure=lambda t: t.enable_movie_levels()
        )

    async def pref(self, words=Q, args=SAVE, tool="movie_volume"):
        results = await films.Movie.ask(
            self,
            words,
            calls=[proposal(tool, args, "app")],
            configure=lambda t: t.enable_movie_levels(),
        )
        self.assertEqual(len(results), 1)
        return results[0]

    async def test_saved_level_used_only_with_the_named_application(self):
        out = await self.pref()
        self.assertTrue(out.get("saved"), out)
        self.assertFalse(self.events)
        self.assertFalse(self.log)
        for value in ("netflix", av.ROOM.casefold(), self.points[0].eid):
            self.assertNotIn(value, json.dumps(self.storage.value).casefold())
        self.house.movie_levels = levels.Preferences(self.storage)
        self.assertEqual((await self.pref(READ_Q, READ))["level"], 56)
        self.assertFalse(self.events)
        actual = await self.ask(films.NETFLIX, films.APP)
        self.assertEqual(actual.get("phase"), "ready", actual)
        self.assertEqual(actual["volume"], 56)
        self.assertEqual(self.ticks, 110)
        self.assertEqual(self.events, ["select_source", "volume", "turn_on"])
        self.ticks = 94
        report = await self.status_read()
        self.assertTrue(report.get("adjusted"), report)
        self.assertEqual(report.get("volume"), 48)
        self.assertEqual(self.events.count("volume"), 1)

    async def test_unrelated_app_uses_commissioned_preset(self):
        await self.pref()
        actual = await self.ask(
            "Start movie night with Hulu", dict(action="start", app="Hulu")
        )
        self.assertEqual(actual.get("volume"), 62, actual)
        self.assertEqual(self.ticks, 122)

    async def test_override_is_for_one_start_and_never_changes_the_saved_level(self):
        await self.pref()
        actual = await self.ask(
            "Start movie night with Netflix at volume 49.", dict(films.APP, volume=49)
        )
        self.assertEqual(actual.get("volume"), 49, actual)
        self.assertEqual(self.ticks, 96)
        self.assertEqual((await self.pref(READ_Q, READ))["level"], 56)
        different = await self.ask(
            "Start movie night with Netflix at volume 58.", dict(films.APP, volume=58)
        )
        self.assertNotEqual(different.get("phase"), "ready", different)
        self.assertEqual(self.events.count("volume"), 1)

    async def test_replace_list_and_forget_only_the_selected_app(self):
        await self.pref()
        out = await self.pref(
            "Set the default movie volume for Hulu to 53.",
            dict(SAVE, app="Hulu", level=53),
        )
        self.assertTrue(out.get("saved"), out)
        out = await self.pref(
            "Remember 55 as my Netflix movie volume.", dict(SAVE, level=55)
        )
        self.assertTrue(out.get("saved"), out)
        listed = await self.pref("List my app volume defaults.", dict(action="list"))
        self.assertEqual(listed.get("levels"), {"Netflix": 55, "Hulu": 53}, listed)
        out = await self.pref("Forget my Netflix movie volume.", FORGET)
        self.assertTrue(out.get("forgotten"), out)
        self.assertFalse(self.events)
        self.assertEqual((await self.pref(READ_Q, READ))["level"], 62)
        self.assertEqual(
            (
                await self.pref(
                    "What's my default volume for Hulu?", dict(READ, app="Hulu")
                )
            )["level"],
            53,
        )

    async def test_unknown_ambiguous_or_unavailable_app_cannot_have_a_default(self):
        for app_list in [[], ["Hulu"], ["Netflix", "Netflix"]]:
            self.player.attributes["source_list"] = app_list
            self.assertNotEqual((await self.pref())["status"], "ok")
        self.assertFalse(self.storage.value)
        self.assertFalse(self.events)

    async def test_no_cross_tool_negations_invented_levels_or_wrong_application(self):
        for q, args in [
            (Q, dict(SAVE, level=57)),
            (Q, dict(SAVE, app="Hulu")),
            (Q, FORGET),
            (Q, dict(SAVE, level=True)),
            ("I used to like Netflix at 56.", SAVE),
            ("Don't remember 56 as my Netflix movie volume", SAVE),
            ("Set Netflix to volume 56", SAVE),
            ("Remember 56 as my Netflix movie volume except at night", SAVE),
            ("Set a different default volume for every app.", SAVE),
            ("Remember 56 as my Netflix movie volume in the other room.", SAVE),
        ]:
            self.assertNotEqual((await self.pref(q, args))["status"], "ok", q)
        for prop in [dict(action="set", value=56), dict(action="movie")]:
            self.assertNotEqual((await self.pref(Q, prop, "tv_volume"))["status"], "ok")
        self.assertFalse(self.storage.value)
        self.assertFalse(self.events)

    async def test_limit_blocks_preference_and_start_before_any_command(self):
        out = await self.pref(
            "Remember 69 as my Netflix movie volume.", dict(SAVE, level=69)
        )
        self.assertNotEqual(out["status"], "ok")
        for q, args in [
            (
                "Start movie night with Netflix at volume 69.",
                dict(films.APP, volume=69),
            ),
            ("Start movie night at volume 52.", dict(films.START, volume=59)),
            ("Start movie night at volume 0.", films.START),
        ]:
            self.assertNotEqual((await self.ask(q, args)).get("phase"), "ready", q)
        self.assertFalse(self.storage.value)
        self.assertFalse(self.events)

    async def test_late_physical_override_wins(self):
        await self.pref()
        self.after = lambda: setattr(self, "ticks", 91)
        out = await self.ask(films.NETFLIX, films.APP)
        self.assertNotEqual(out.get("phase"), "ready")
        self.assertEqual(self.events, ["select_source"])
        self.assertEqual(self.ticks, 91)

    async def test_negative_and_unsafe_levels_in_storage_stop_before_start(self):
        await self.pref()
        d = next(iter(self.storage.value.values()))
        for level in [None, True, 67, -10, 0, 62.5]:
            d[next(iter(d))] = level
            self.house.movie_levels = levels.Preferences(self.storage)
            out = await self.ask(films.NETFLIX, films.APP)
            self.assertNotEqual(out.get("phase"), "ready", out)
            self.assertFalse(self.events)

    async def test_mismatched_or_disabled_feature_cannot_send_volume(self):
        for v in (None, True, 66, 0, "44", -23):
            args = dict(films.APP, volume=v)
            out = await self.turn().call("movie_night", args)
            self.assertEqual(out.get("status"), "invalid", out)
        out = await films.Movie.ask(
            self, "Start movie night with Netflix at volume 55.", films.APP
        )
        self.assertEqual(out["status"], "not_configured")
        self.assertFalse(self.events)

    async def test_storage_failure_and_muted_receiver(self):
        self.storage.fail = True
        self.assertNotEqual((await self.pref())["status"], "ok")
        self.assertFalse(self.storage.value)
        self.storage.fail = False
        await self.pref()
        self.muted = "on"
        out = await self.ask(films.NETFLIX, films.APP)
        self.assertEqual(out["status"], "receiver_muted", out)
        self.assertFalse(self.events)
