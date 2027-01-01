"""Local lighting memory with fake storage, paired speech and synthetic lamps."""

import copy
import json
import unittest
from dataclasses import replace
from types import SimpleNamespace as NS
import test_movie_night as films
import test_room_program as program
import test_viewing as av
from test_combined import proposal
from fixture_house import light_memory as memory

SAVE = {"action": "save", "name": "Reading"}
APPLY = {"action": "apply", "name": "Reading"}
SAVE_WORDS = "Save the way this room looks right now as Reading."
APPLY_WORDS = "Restore my Reading lights."
UNDO = {"action": "undo"}
UNDO_WORDS = "Undo only your last change to this room."
PREF_WORDS = "Learn my preferred lighting for every time I say movie night."
PREF = {"action": "remember_movie"}
CINEMA = "Make the West Bedroom feel like the cinema without starting a movie."


class Store:
    fail = False
    value = None

    async def async_load(self):
        return copy.deepcopy(self.value)

    async def async_save(self, item):
        if self.fail:
            raise OSError
        self.value = copy.deepcopy(item)


class Lighting(unittest.IsolatedAsyncioTestCase):
    setUpRoom = program.ProgramCase.setUpRoom
    turn = program.ProgramCase.turn
    use_start = program.ProgramCase.use_start
    pause = program.ProgramCase.pause
    relative_setup = program.ProgramCase.relative_setup
    receiver = films.Movie.receiver
    control = films.Movie.control
    ready = films.Movie.ready
    level = films.Movie.level
    point_level = films.Movie.point_level

    def setUp(self):
        films.Movie.setUp(self)
        self.storage = Store()
        self.house.lighting = memory.Book(self.storage)
        for p in self.points:
            if p.kind == "light":
                self.hass.states[p.eid] = NS(last_updated=0)
        self.n = 0

    async def send(self, domain, service, args, **kw):
        if domain != "light":
            return await films.Movie.send(self, domain, service, args, **kw)
        self.events.append((service, len(args["entity_id"])))
        for i, p in enumerate(self.points):
            if p.eid not in args["entity_id"]:
                continue
            if self.fault == "lost":
                raise TimeoutError
            self.hass.states[p.eid].last_updated += 1
            if service == "turn_off":
                self.points[i] = replace(p, state="off")
            elif service == "turn_on":
                self.level(i, args.get("brightness_pct", 90))
            else:
                self.fail("unsupported effect")
        self.after()

    async def ask(self, words=SAVE_WORDS, args=SAVE, tool="room_lighting", config=None):
        def configure(t):
            t.enable_lighting()
            if config:
                config(t)

        result = await films.Movie.ask(
            self, words, calls=[proposal(tool, args, "lights")], configure=configure
        )
        self.assertEqual(len(result), 1)
        self.assertNotIn("fixture-lamp", str(result))
        self.assertNotIn(self.points[0].eid, str(result))
        return result[0]

    async def test_store_by_name_preview_restore_and_forget_across_reloads(self):
        receipt = await self.ask()
        self.assertEqual(receipt["status"], "ok", receipt)
        self.assertFalse(self.events)
        self.assertNotIn(self.points[0].eid, json.dumps(self.storage.value))
        self.assertNotIn(av.ROOM, json.dumps(self.storage.value))
        self.level(0, 75)
        self.level(2, 12)
        self.house.lighting = memory.Book(self.storage)
        listing = await self.ask("What lighting presets do I have?", {"action": "list"})
        self.assertIn("reading", listing["names"])
        preview = await self.ask(
            "Preview my Reading lights", dict(APPLY, action="preview")
        )
        self.assertEqual(preview["changes"], 2)
        self.assertFalse(self.events)
        result = await self.ask(APPLY_WORDS, APPLY)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["confirmed"], 2)
        self.assertEqual(self.point_level(), 44)
        self.assertEqual(self.points[2].state, "off")
        self.assertEqual(self.events, [("turn_off", 1), ("turn_on", 1)])
        await self.ask("Forget my Reading lights.", dict(SAVE, action="forget"))
        self.assertEqual((await self.ask(APPLY_WORDS, APPLY))["status"], "not_found")
        self.assertFalse(self.house.busy)

    async def test_wrong_name_negation_or_model_shortcut_never_changes_lamps(self):
        await self.ask()
        self.level(0, 31)
        for q, args in [
            ("Don't restore my Reading lights", APPLY),
            ("Preview my Reading lights", APPLY),
            ("Restore Reading lights in the Kitchen", APPLY),
            ("I read that you can restore my Reading lights", APPLY),
            (SAVE_WORDS, APPLY),
            ("Turn off the movie", UNDO),
            (APPLY_WORDS, dict(APPLY, name="Evening")),
        ]:
            with self.subTest(q=q):
                self.assertNotEqual((await self.ask(q, args))["status"], "ok")
                self.assertFalse(self.events)
        out = await self.ask(
            APPLY_WORDS, dict(steps=[dict(kind="light", action="on")]), "home_control"
        )
        self.assertNotEqual(out["status"], "ok")
        self.assertFalse(self.events)

    async def test_invalid_look_or_preview_cannot_be_replaced_by_ordinary_control(self):
        for text in (
            "Don't restore my Reading lights",
            "Restore Reading lights in the Kitchen",
            "Can you preview my first Reading lights rather than turn them on?",
            "Forget this lighting preset please",
        ):
            out = await self.ask(
                text, dict(steps=[dict(kind="light", action="on")]), "home_control"
            )
            self.assertNotEqual(out["status"], "ok", text)
            self.assertFalse(self.events)

    async def test_zero_in_movie_store_fails_before_startup(self):
        await self.ask(PREF_WORDS, PREF)
        saved = next(iter(self.storage.value.values()))[memory.MOVIE]
        saved[next(iter(saved))] = 0
        self.house.lighting = memory.Book(self.storage)
        out = await films.Movie.ask(self, "Get everything ready for a movie.")
        self.assertNotEqual(out["status"], "ok", out)
        self.assertFalse(self.events)

    async def test_no_cross_room_lookup_or_retarget_on_registry_change(self):
        await self.ask()
        self.level(0, 30)
        orig = self.origin
        self.origin = ("other", av.SPEAKER, av.ROOM)
        self.assertNotEqual((await self.ask(APPLY_WORDS, APPLY))["status"], "ok")
        self.origin = orig
        previous = self.points[0]
        for p in (
            replace(previous, allowed=False),
            replace(previous, identity="changed"),
            replace(previous, state="unavailable"),
            replace(previous, room="Office"),
        ):
            self.points[0] = p
            self.assertNotEqual((await self.ask(APPLY_WORDS, APPLY))["status"], "ok")
        self.points[0] = previous
        self.policy["lights"] = False
        self.assertNotEqual((await self.ask(APPLY_WORDS, APPLY))["status"], "ok")
        self.assertFalse(self.events)

    async def test_declarative_state_and_no_overwrite_without_explicit_request(self):
        await self.ask()
        original = copy.deepcopy(self.storage.value)
        self.level(0, 88)
        self.assertEqual((await self.ask())["status"], "already_saved")
        self.assertEqual(original, self.storage.value)
        self.storage.fail = True
        self.assertNotEqual(
            (await self.ask("Replace my Reading lights", dict(SAVE, action="replace")))[
                "status"
            ],
            "ok",
        )
        self.assertEqual(original, self.storage.value)
        self.storage.fail = False
        self.assertEqual((await self.ask(APPLY_WORDS, APPLY))["status"], "ok")
        self.assertEqual(self.point_level(), 44)

    async def test_undo_only_affected_lights_once(self):
        await self.ask()
        self.level(0, 82)
        self.assertEqual((await self.ask(APPLY_WORDS, APPLY))["status"], "ok")
        self.level(1, 12)
        self.assertEqual((await self.ask(UNDO_WORDS, UNDO))["status"], "ok")
        self.assertEqual(self.point_level(), 82)
        self.assertEqual(self.point_level(1), 12)
        self.assertNotEqual((await self.ask(UNDO_WORDS, UNDO))["status"], "ok")
        self.assertEqual(len(self.events), 2)

    async def test_undo_refuses_a_changed_state_even_if_the_level_returns(self):
        await self.ask()
        self.level(0, 82)
        await self.ask(APPLY_WORDS, APPLY)
        self.hass.states[self.points[0].eid].last_updated += 1
        out = await self.ask("Undo the last thing I said.", UNDO)
        self.assertNotEqual(out["status"], "ok")
        self.assertEqual(len(self.events), 1)

    async def test_room_movie_lights_only_leaves_dark_and_dimmer_fixtures_untouched(
        self,
    ):
        result = await self.ask(CINEMA, dict(action="cinema", room=av.ROOM))
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(self.events, [("turn_on", 1)])
        self.assertEqual(self.point_level(), 15)
        self.assertEqual(self.point_level(1), 8)
        self.assertEqual(self.points[2].state, "off")
        self.assertFalse(self.log)

    async def test_normal_light_control_provides_an_undo_and_second_write_cancels_it(
        self,
    ):
        turn = self.turn()
        turn.assist.api = None
        req = dict(steps=[dict(kind="light", action="set", room="here", value=32)])
        self.assertEqual((await turn.call("home_control", req))["status"], "ok")
        self.assertEqual(self.point_level(), 32)
        self.assertEqual(
            (await self.ask("Undo the last thing I said.", UNDO))["status"], "ok"
        )
        self.assertEqual(
            (self.point_level(), self.point_level(1), self.points[2].state),
            (44, 8, "off"),
        )
        turn = self.turn()
        turn.assist.api = None
        self.assertEqual((await turn.call("home_control", req))["status"], "ok")
        await self.turn().call("television", {"action": "pause", "room": "unknown"})
        self.assertEqual(
            (await self.ask(UNDO_WORDS, UNDO))["status"], "nothing_to_undo"
        )

    async def test_music_command_but_not_status_invalidates_the_last_light_change(self):
        from unittest.mock import AsyncMock

        turn = self.turn()
        turn.assist.api = None
        req = dict(steps=[dict(kind="light", action="set", room="here", value=32)])
        self.assertEqual((await turn.call("home_control", req))["status"], "ok")
        for action, valid in (("status", True), ("stations", True), ("pause", False)):
            music = self.turn()
            music.legacy = NS(call=AsyncMock(return_value={"status": "ok"}))
            self.assertEqual(
                (await music.call("music", {"action": action}))["status"], "ok"
            )
            self.assertEqual(turn.origin in self.house.lighting.receipts, valid, action)
        self.assertEqual(
            (await self.ask(UNDO_WORDS, UNDO))["status"], "nothing_to_undo"
        )
        self.assertEqual(self.point_level(), 32)

    async def test_stored_names_do_not_have_to_be_hard_coded(self):
        out = await self.ask(
            "Save these lights as Board Games.", dict(action="save", name="Board games")
        )
        self.assertEqual(out["status"], "ok", out)
        self.level(0, 92)
        self.assertEqual(
            (
                await self.ask(
                    "Use my board games lighting",
                    dict(action="apply", name="board games"),
                )
            )["status"],
            "ok",
        )
        self.assertEqual(self.point_level(), 44)
        fail = await self.ask(
            "Forget my board games lights", dict(action="forget", name="Reading")
        )
        self.assertNotEqual(fail["status"], "ok")

    async def test_unnamed_and_evening_snapshots_are_distinct(self):
        await self.ask(
            "Capture this room just as it is so I can get it back later.",
            {"action": "save"},
        )
        self.level(0, 77)
        await self.ask(
            "Save this lighting as Evening", dict(action="save", name="evening")
        )
        self.level(0, 90)
        await self.ask("Restore the saved snapshot", dict(action="apply"))
        self.assertEqual(self.point_level(), 44)
        out = await self.ask(
            "The guests are here, put on the normal evening setup.",
            dict(action="apply", name="Evening"),
        )
        self.assertEqual(out["scope"], "lights")
        self.assertEqual(self.point_level(), 77)

    async def test_movie_preference_is_per_dimmer_and_never_brightens(self):
        self.level(0, 24)
        self.level(1, 32)
        result = await self.ask(PREF_WORDS, PREF)
        self.assertTrue(result.get("preference"), result)
        self.assertFalse(self.events)
        self.level(0, 51)
        self.level(1, 12)
        self.house.lighting = memory.Book(self.storage)
        out = await films.Movie.ask(self, "Get everything ready for a movie.")
        self.assertEqual(out["phase"], "ready", out)
        self.assertTrue(out["saved_lighting"])
        self.assertNotIn("dim", out)
        self.assertEqual(
            (self.point_level(), self.point_level(1), self.points[2].state),
            (24, 12, "off"),
        )
        self.player.state = "playing"
        self.player.attributes.update(media_title="Fixture")
        self.assertEqual(
            (await films.Movie.ask(self, "Take a movie break", {"action": "break"}))[
                "phase"
            ],
            "break",
        )
        self.assertEqual(self.point_level(), 51)
        self.assertEqual(
            (await films.Movie.ask(self, "Resume movie night", {"action": "resume"}))[
                "phase"
            ],
            "ready",
        )
        self.assertEqual(self.point_level(), 24)
        result = await self.ask(
            "Forget my movie night lighting", {"action": "forget_movie"}
        )
        self.assertTrue(result["forgotten"])

    async def test_explicit_dim_beats_preference_and_stale_fixture_blocks_default(self):
        await self.ask(PREF_WORDS, PREF)
        self.points[0] = replace(self.points[0], identity="replacement")
        out = await films.Movie.ask(self, "Get everything ready for a movie.")
        self.assertEqual(out["status"], "saved_lights_changed")
        self.assertFalse(self.events)
        out = await films.Movie.ask(self, films.EXPLICIT)
        self.assertEqual(out["phase"], "ready")
        self.assertEqual(self.point_level(), 15)

    async def test_missing_metadata_or_extra_approval_cannot_be_bypassed(self):
        for args in [
            dict(SAVE, name="a name and then"),
            dict(SAVE, path="anything"),
            dict(action="cinema", room="all"),
            dict(action="undo", name="reading"),
            dict(action="apply", room="Study"),
            dict(action="forget", name="_movie"),
        ]:
            self.assertNotEqual(
                (await self.turn().call("room_lighting", args))["status"], "ok", args
            )
        self.assertFalse(self.events)
        self.assertIsNone(self.storage.value)
        self.points[0] = replace(self.points[0], identity="")
        self.assertNotEqual((await self.ask())["status"], "ok")
        self.assertIsNone(self.storage.value)

    async def test_scope_lock_and_no_retry_after_timeout(self):
        await self.ask()
        self.level(0, 77)
        with self.house.reserve([self.points[0].eid]):
            self.assertEqual((await self.ask(APPLY_WORDS, APPLY))["status"], "busy")
        self.fault = "lost"
        self.assertEqual((await self.ask(APPLY_WORDS, APPLY))["status"], "unconfirmed")
        self.assertEqual(len(self.events), 1)
        self.assertEqual(
            (await self.ask(UNDO_WORDS, UNDO))["status"], "nothing_to_undo"
        )
        self.assertFalse(self.house.busy)

    async def test_expired_and_reloaded_undo_do_not_restore(self):
        await self.ask()
        self.level(0, 80)
        await self.ask(APPLY_WORDS, APPLY)
        receipt = self.house.lighting.receipts[self.origin]
        self.house.lighting.receipts[self.origin] = replace(
            receipt, at=receipt.at - 121
        )
        self.assertEqual(
            (await self.ask(UNDO_WORDS, UNDO))["status"], "nothing_to_undo"
        )
        self.level(0, 83)
        await self.ask(APPLY_WORDS, APPLY)
        self.house.lighting = memory.Book(self.storage)
        self.assertEqual(
            (await self.ask(UNDO_WORDS, UNDO))["status"], "nothing_to_undo"
        )

    async def test_manual_change_after_first_command_stops_second_command(self):
        await self.ask()
        self.level(0, 81)
        self.level(2, 75)
        self.after = lambda: self.level(0, 19)
        out = await self.ask(APPLY_WORDS, APPLY)
        self.assertEqual(out["status"], "partial")
        self.assertEqual(len(self.events), 1)
        self.assertEqual(self.point_level(), 19)
        self.assertFalse(self.house.lighting.receipts)
