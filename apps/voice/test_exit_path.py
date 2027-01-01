"""Synthetic exit lighting, projector, and exact-target shade receipts."""

from dataclasses import replace
import json
import unittest
from unittest.mock import patch
import test_lighting_memory as lighting
import test_movie_night as cinema
import test_viewing as av
from test_combined import proposal
from fixture_house import exit_path, home_actions

TEACH = "Teach my bathroom path."
SAVE = "Save my bathroom path."
END = "Good night, leave a path to the bathroom and put away the projector."


class Exit(unittest.IsolatedAsyncioTestCase):
    setUpRoom = cinema.Movie.setUpRoom
    turn = cinema.Movie.turn
    use_start = cinema.Movie.use_start
    pause = cinema.Movie.pause
    relative_setup = cinema.Movie.relative_setup
    receiver = av.Session.receiver
    control = av.Session.control
    ready = cinema.Movie.ready
    level = cinema.Movie.level
    point_level = cinema.Movie.point_level
    send = lighting.Lighting.send

    def setUp(self):
        lighting.Lighting.setUp(self)
        self.private = lighting.Store()
        self.house.paths = exit_path.Paths(self.private)
        self.points[1] = replace(self.points[1], state="off")
        self.player.state = "playing"
        self.player.attributes["media_title"] = "Fixture episode"

    async def ask(self, words=END, action="end", tool="exit_path", args=None):
        def enable(t):
            t.enable_lighting()
            t.enable_exit()

        out = (
            await cinema.Movie.ask(
                self,
                words,
                calls=[proposal(tool, args or {"action": action}, "path")],
                configure=enable,
            )
        )[0]
        self.assertNotIn(self.points[0].eid, str(out))
        return out

    async def teach(self):
        result = await self.ask(TEACH, "teach")
        self.assertEqual(result.get("lamps"), 1, result)
        self.assertTrue(result.get("preview"))
        self.assertFalse(self.private.value)
        self.assertTrue((await self.ask(SAVE, "save")).get("saved"))
        self.assertFalse(self.events)
        self.assertFalse(self.log)
        self.assertNotIn(self.points[0].eid, json.dumps(self.private.value))

    async def test_requires_user_preview_and_unchanged_fixture_set(self):
        self.assertEqual((await self.ask())["status"], "path_missing")
        self.assertNotEqual((await self.ask(SAVE, "save"))["status"], "ok")
        await self.ask(TEACH, "teach")
        self.level(1, 20)
        self.assertNotEqual((await self.ask(SAVE, "save"))["status"], "ok")
        await self.ask(TEACH, "teach")
        with patch.object(exit_path, "clock", return_value=9e9):
            self.assertNotEqual(
                (await self.turn().call("exit_path", dict(action="save")))["status"],
                "ok",
            )
        self.assertFalse(self.events)
        self.assertFalse(self.private.value)

    async def test_path_raises_only_named_light_before_pause_and_stow(self):
        await self.teach()
        self.house.paths = exit_path.Paths(self.private)
        self.level(0, 7)
        self.level(1, 89)
        result = await self.ask()
        self.assertEqual(result.get("status"), "sent", result)
        self.assertTrue(result["path_lit"])
        self.assertFalse(result.get("travel_confirmed"))
        self.assertEqual((self.point_level(), self.point_level(1)), (44, 89))
        self.assertEqual(self.events, [("turn_on", 1), "media_pause"])
        self.assertEqual(self.log, ["view-status", "view-status", "view-end apple_tv"])
        self.assertFalse(self.house.busy)
        self.assertFalse(self.house.lighting.receipts)
        self.status = av.OFF.copy()
        self.assertTrue((await self.ask())["already"])
        self.assertEqual(self.log.count("view-end apple_tv"), 1)

    async def test_slow_status_does_not_start_the_path(self):
        await self.teach()
        self.level(0, 4)
        with patch.object(exit_path, "clock", side_effect=[0, 3.1, 3.2]):
            result = await self.ask()
        self.assertEqual(result["status"], "expired")
        self.assertEqual(self.point_level(), 4)
        self.assertFalse(self.events)
        self.assertEqual(self.log, ["view-status"])

    async def test_timeout_and_late_receipts_never_skip_a_shutdown_precondition(self):
        await self.teach()
        self.level(0, 4)
        with patch.object(exit_path.lights, "illuminate", side_effect=TimeoutError):
            result = await self.ask()
        self.assertEqual(
            (result["stage"], result["shutdown_requested"]), ("lights", False)
        )
        with patch.object(exit_path, "clock", side_effect=[0, 0.51, 3.2]):
            late = await self.ask()
        self.assertEqual(late["status"], "partial")
        self.assertTrue(late["path_lit"])
        self.assertFalse(late["shutdown_requested"])
        self.assertEqual(self.events, [("turn_on", 1)])
        self.assertEqual(self.log, ["view-status", "view-status"])

    async def test_block_lost_light_or_changed_source_and_keep_light(self):
        await self.teach()
        self.level(0, 9)
        self.fault = "lost"
        failed = await self.ask()
        self.assertNotIn(failed["status"], ("ok", "sent"))
        self.assertNotIn("view-end apple_tv", self.log)
        self.assertNotIn("media_pause", self.events)
        self.fault = None
        self.after = lambda: setattr(self, "status", dict(av.ACTIVE, source="xbox"))
        changed = await self.ask()
        self.assertEqual(changed["status"], "partial", changed)
        self.assertTrue(changed["path_lit"])
        self.assertEqual(self.point_level(), 44)
        self.assertFalse(any(c.startswith("view-end ") for c in self.log))

    async def test_light_only_is_independent_and_forget_prevents_stow(self):
        await self.teach()
        self.points[0] = replace(self.points[0], state="off")
        sample = await self.ask("Preview my bathroom path", "preview")
        self.assertEqual(sample.get("changes"), 1)
        self.assertFalse(self.events)
        out = await self.ask("Light my path to the bathroom", "light")
        self.assertTrue(out["path_lit"])
        self.assertEqual(self.point_level(), 44)
        self.assertTrue(
            (await self.ask("Forget my bathroom path", "forget"))["forgotten"]
        )
        self.assertEqual((await self.ask())["status"], "path_missing")
        self.assertFalse(self.log)

    async def test_no_unplanned_darkness_or_collision_with_changed_lamps(self):
        self.points[0] = replace(self.points[0], state="off")
        self.assertNotEqual((await self.ask(TEACH, "teach"))["status"], "ok")
        self.level(0, 48)
        await self.teach()
        self.points[0] = replace(self.points[0], identity="changed")
        self.assertNotIn((await self.ask())["status"], ("ok", "sent"))
        self.assertFalse(self.events)
        self.assertFalse(self.log)

    async def test_no_motion_from_ambiguous_hypothetical_or_downgraded_request(self):
        await self.teach()
        for words in (
            "Good night.",
            "Don't put away the projector and light my path.",
            "Show me the path.",
            "When the projector is up, turn the lights on.",
            "Good night, leave the projector out.",
        ):
            self.assertNotIn((await self.ask(words))["status"], ("ok", "sent"))
        for name, args in (
            ("viewing_session", dict(action="end", source="current")),
            (
                "home_control",
                dict(steps=[dict(kind="light", action="on", room="here")]),
            ),
        ):
            self.assertNotIn(
                (await self.ask(tool=name, args=args))["status"], ("ok", "sent")
            )
        self.assertFalse(self.events)
        self.assertFalse(self.log)

    async def test_bright_path_kept_and_busy_route_refused_before_light_change(self):
        await self.teach()
        self.level(0, 7)
        self.status = dict(av.ACTIVE, status="busy")
        self.assertEqual((await self.ask())["status"], "busy")
        self.assertFalse(self.events)
        self.level(0, 73)
        self.status = av.OFF.copy()
        result = await self.ask()
        self.assertTrue(result["already"])
        self.assertEqual(self.point_level(), 73)
        self.assertFalse(self.events)

    async def test_policy_and_pairing_changes_block_stored_path(self):
        await self.teach()
        self.level(0, 3)
        for key in ("lights", "playback", "native_assist", "follow_device_area"):
            with patch.dict(self.policy, {key: False}):
                a = await self.turn().call("exit_path", dict(action="end"))
                self.assertNotIn(a["status"], ("ok", "sent"))
        for words in (
            "Teach the bathroom path downstairs.",
            "Put away the projector and light the bathroom path in the den.",
            "Light my bathroom path when the movie ends.",
            "If the game is over, put the projector away and leave my bathroom path on.",
        ):
            self.assertNotIn((await self.ask(words))["status"], ("ok", "sent"))
        self.assertFalse(self.events)
        self.assertFalse(self.log)

    def test_shade_evidence_in_program_contains_no_names(self):
        from turn_assessment import evidence
        from test_room_skills import record

        sample = record(text="Finish")
        sample.update(assistant=[dict(text="OK")])
        row = dict(
            kind="shade",
            action="open",
            targets=1,
            confirmed=0,
            status="sent",
            name="private",
            shade_states={"opening": 1},
        )
        tail = dict(
            kind="viewing",
            action="end",
            status="sent",
            projector_off=True,
            service_off=True,
            stow_signals=False,
            extra="private",
        )
        call = dict(
            name="room_run",
            layer="adapter",
            state="returned",
            arguments={},
            result=dict(status="sent", steps=[row, tail]),
        )
        sample["calls"] = [call]
        result = evidence(sample)["calls"][0]["steps"]
        self.assertNotIn("private", str(result))
        self.assertFalse(result[1]["stow_signals"])
        self.assertTrue(result[1]["projector_off"])
        self.assertEqual(result[0]["shade_states"], {"opening": 1})
        for bad in ({"private": 1}, {"open": True}, {"open": 2}, [1], {}):
            row["shade_states"] = bad
            self.assertNotIn("shade_states", evidence(sample)["calls"][0]["steps"][0])

    def test_partial_or_moving_shade_never_confirms_full_open(self):
        (step,) = self.house.prepare([dict(kind="shade", action="open", room="here")])
        (p,) = step.targets
        for state, pct, label in (
            ("open", None, "open_position_unknown"),
            ("open", 36, "partial"),
            ("opening", 16, "opening"),
            ("open", 100, "open"),
            ("unavailable", None, "unavailable"),
        ):
            seen = replace(p, state=state, attrs=dict(p.attrs, position_pct=pct))
            result = home_actions.outcome([step], {p.eid: seen}, {p.eid})
            self.assertEqual(result["steps"][0]["shade_states"], {label: 1})
            self.assertEqual(result["confirmed"], int(label == "open"))
            self.assertNotIn(p.eid, str(result))
        almost = replace(p, state="open", attrs=dict(p.attrs, position_pct=99))
        self.assertFalse(
            home_actions.confirmed(replace(step, action="set", value=100), almost)
        )
        replaced = replace(
            p, state="open", attrs=dict(p.attrs, position_pct=100), identity="different"
        )
        result = home_actions.outcome([step], {p.eid: replaced}, {p.eid})
        self.assertEqual(result["confirmed"], 0)
        self.assertNotIn("shade_states", result["steps"][0])
