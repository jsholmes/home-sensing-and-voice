"""Synthetic room programs. Nothing here can reach a device or network."""

import asyncio
import json
import unittest
from dataclasses import replace
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import home_tools
import test_viewing as theater
from live_session import tool_outputs
from test_combined import proposal
from test_native_house import device

ON = {"kind": "light", "action": "on", "room": "here"}
END = {"action": "end", "source": "current"}
LIGHT = {"steps": [ON]}
WORDS = "Switch the lights on and turn off the film."
PAIR = [
    proposal("home_control", LIGHT, "lights"),
    proposal("viewing_session", END, "screen"),
]


class ProgramCase(unittest.IsolatedAsyncioTestCase):
    # Reuse only simulation fixtures, not the original suite's tests.
    setUpRoom = theater.Session.setUp
    receiver = theater.Session.receiver
    control = theater.Session.control
    turn = theater.Session.turn
    pause = theater.Session.pause
    use_start = theater.Session.use_start

    def setUp(self):
        self.setUpRoom()
        self.policy["viewing"] = replace(theater.PROFILE, startup=True)
        self.policy.update(lights=True)
        self.light = replace(
            device("light", "Desk", room=theater.ROOM, state="off", dimmable=True),
            identity="fixture-lamp",
        )
        self.points = [self.light]
        self.house.points = lambda only=None: [
            p for p in self.points if only is None or p.eid in only
        ]
        self.hass.services.async_call = AsyncMock(side_effect=self.send)
        self.side = self.turn()
        self.side.assist.api = None
        self.side.assist.get = AsyncMock()
        self.writes = []

    async def send(self, domain, action, args, **kw):
        self.writes.append((domain, action))
        if domain == "media_player":
            return await self.pause(domain, action, args, **kw)
        self.log.append(domain + "." + action)
        self.points = [
            replace(p, state="on" if action == "turn_on" else "off")
            if p.eid in args["entity_id"]
            else p
            for p in self.points
        ]

    async def run_program(self, calls, words=WORDS):
        tools = theater.Session.tools(self, words, enable=False)
        tools.enable_viewing(startup=True)
        tools.combined = True
        tools.enable_programs()
        self.bridge = tools
        ch = theater.link.Channel()
        ch.reader, ch.writer = self.outgoing.reader, self.incoming
        server = asyncio.create_task(ch.serve("synthetic", self.side.call))
        try:
            return [
                json.loads(it["output"])
                async for it in tool_outputs({}, calls, tools, [], set())
            ]
        finally:
            self.outgoing.close()
            await asyncio.wait_for(server, 1)

    async def test_coordinated_shutdown(self):
        results = await self.run_program(PAIR)
        self.assertEqual([r["status"] for r in results], ["ok", "sent"])
        self.assertEqual(
            self.log,
            [
                "view-status",
                "light.turn_on",
                "view-status",
                "pause",
                "view-end apple_tv",
            ],
        )
        self.assertFalse(self.house.busy)
        self.assertTrue(self.side.used)
        self.assertTrue(self.bridge.used)

    def test_end_film_is_player_specific(self):
        self.assertEqual(
            home_tools.viewing_request("Turn off the movie.", theater.ROOM), "apple_tv"
        )

    async def explicit(self, *steps, words=WORDS):
        return (
            await self.run_program(
                [proposal("room_program", {"steps": list(steps)}, "program")], words
            )
        )[0]

    async def test_model_generated_program_and_empty_repeat(self):
        self.points = [replace(self.light, state="on")]
        self.player.state = "paused"
        result = await self.explicit(ON, dict(kind="viewing", **END))
        self.assertEqual(result["status"], "sent")
        self.assertTrue(result["steps"][0]["already"])
        self.assertEqual(self.log, ["view-status", "view-status", "view-end apple_tv"])
        self.assertEqual(self.bridge.program_ack, "Done.")
        self.assertEqual(
            (await self.side.call("room_run", {"indices": [0, 1]}))["status"], "blocked"
        )

    async def test_status_conflicts_before_dispatch(self):
        self.status = dict(theater.ACTIVE, source="xbox")
        self.source = "G1"
        results = await self.run_program(PAIR)
        self.assertEqual([r["status"] for r in results], ["other_input"] * 2)
        self.assertFalse(self.writes)
        self.assertEqual(self.log, ["view-status"])

    async def test_missing_or_misdirected_commands_fail_closed(self):
        for text in (
            "Don't switch on the lights and turn off the film.",
            "Would it turn off the film if I turned on the lights?",
            "Turn on the lights and turn off the TV in another room.",
            "Turn up the sound and switch off the film.",
            "Turn off the lights and turn off the film.",
            "Turn on the lights and pause the movie.",
            "Turn on the lights but leave the movie on.",
            "Turn off the movie.",
            "",
            None,
        ):
            with self.subTest(text=text):
                self.side = self.turn()
                r = await self.run_program(PAIR, text)
                self.assertEqual(r[0]["status"], "need_explicit_request")
        self.assertFalse(self.log)
        self.assertFalse(self.writes)

    async def test_stop_on_light_failure(self):
        self.hass.services.async_call.side_effect = OSError("fake")
        out = await self.run_program(PAIR)
        self.assertEqual(out[0]["status"], "unconfirmed")
        self.assertEqual(out[1]["status"], "not_executed")
        self.assertEqual(self.log, ["view-status"])
        self.assertIsNone(self.bridge.program_ack)
        self.assertFalse(self.house.busy)

    async def test_revalidation_after_lighting(self):
        async def change(*args, **kwargs):
            await self.send(*args, **kwargs)
            self.status = dict(theater.ACTIVE, source="ps5")
            self.source = "G2"

        self.hass.services.async_call.side_effect = change
        out = await self.run_program(PAIR)
        self.assertEqual(out[0]["status"], "ok")
        self.assertIn(out[1]["status"], ["other_input", "changed"])
        self.assertEqual(self.log, ["view-status", "light.turn_on", "view-status"])
        self.assertIsNone(self.bridge.program_ack)

    async def test_no_branch_tampering_or_reuse(self):
        args = {"steps": [dict(ON, when="lights_on")]}
        result = await self.side.call("room_prepare", args)
        self.assertEqual(result, {"status": "prepared", "facts": {"lights": "off"}})
        for req in ([0], [0, 0], [True], []):
            result = await self.side.call("room_run", {"indices": req})
            self.assertNotEqual(result["status"], "ok")
        self.assertFalse(self.writes)

    async def test_fresh_confirmation_required(self):
        args = {"steps": [ON]}
        self.assertEqual(
            (await self.side.call("room_prepare", args))["status"], "prepared"
        )
        self.points = [replace(self.light, identity="replacement")]
        late = await self.side.call("room_run", {"indices": [0]})
        self.assertEqual(late["status"], "changed")
        self.assertFalse(self.writes)
        self.side = self.turn()
        await self.side.call("room_prepare", args)
        self.side.room_plan.deadline = 0
        self.assertEqual(
            (await self.side.call("room_run", {"indices": [0]}))["status"], "expired"
        )
        self.assertFalse(self.writes)

    async def test_three_instructions_with_a_runtime_branch(self):
        self.points.append(
            replace(
                device("fan", "Air", room=theater.ROOM, kind="fan"), identity="fake-fan"
            )
        )
        result = await self.explicit(
            dict(ON, when="lights_off"),
            {"kind": "fan", "action": "on", "when": "paused"},
            {"kind": "television", "action": "pause", "when": "playing"},
            words="Check this room.",
        )
        self.assertEqual(
            [r["status"] for r in result["steps"]], ["ok", "skipped", "ok"]
        )
        self.assertEqual(result["steps"][-1]["verified_playback"], "paused")
        self.assertEqual(self.log, ["light.turn_on", "pause"])

    async def test_local_read_only_guard_does_not_need_a_tv_write(self):
        result = await self.explicit(dict(ON, when="playing"))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(self.log, ["light.turn_on"])

    async def test_read_only_light_guard_on_tv_command(self):
        result = await self.explicit(
            {"kind": "television", "action": "pause", "when": "lights_off"}
        )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(self.log, ["pause"])

    async def test_changed_read_only_condition_invalidates_plan(self):
        ready = await self.side.call(
            "room_prepare", {"steps": [dict(ON, when="playing")]}
        )
        self.assertEqual(ready["status"], "prepared")
        self.player.state = "paused"
        result = await self.side.call("room_run", {"indices": [0]})
        self.assertEqual(result["status"], "changed")
        self.assertFalse(self.writes)

    async def test_guard_unknown_does_not_mean_off(self):
        self.points = [replace(self.light, state="unavailable")]
        result = await self.explicit(
            {"kind": "television", "action": "pause", "when": "lights_off"}
        )
        self.assertEqual(result["status"], "unavailable")
        self.assertFalse(self.writes)

    async def test_guard_reads_only_the_speaking_room(self):
        self.points.append(
            replace(
                self.light,
                eid="light.other",
                room="Remote",
                identity="fixture-other",
                state="on",
            )
        )
        result = await self.explicit(dict(ON, when="lights_off"))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(self.log, ["light.turn_on"])

    async def test_wake_prefix_and_comma(self):
        data = await self.run_program(
            PAIR, "Hey Jarvis, turn on the lights in here, and turn off the movie."
        )
        self.assertEqual([r["status"] for r in data], ["ok", "sent"])

    async def test_cannot_redirect_here_with_an_explicit_foreign_target(self):
        result = await self.explicit(
            dict(ON, room="Remote"),
            dict(kind="viewing", **END),
            words="Turn on the lights here and turn off the movie.",
        )
        self.assertEqual(result["status"], "need_explicit_request")
        self.assertFalse(self.log)

    async def test_false_condition_no_effects(self):
        result = await self.explicit(dict(ON, when="lights_on"))
        self.assertEqual(result["status"], "skipped")
        self.assertFalse(self.writes)

    async def test_unsafe_or_unsupported_blocks_whole_plan(self):
        for extra in [
            {"kind": "scene", "action": "activate"},
            {"kind": "light", "action": "on", "room": "all"},
            {"kind": "light", "action": "on", "entity_id": "raw"},
            {"kind": "viewing", "action": "end", "when": "paused"},
            {"kind": "switch", "action": "off"},
            {"kind": "fan", "action": "on", "room": "Unknown"},
            {"kind": "light", "action": "on", "when": "invalid"},
            {"kind": "light", "action": "set", "value": True},
            {"kind": "web_lookup", "action": "find"},
            {"kind": "television", "action": "wake"},
        ]:
            with self.subTest(extra=extra):
                self.side = self.turn()
                result = await self.explicit(ON, extra)
                self.assertNotIn(result["status"], ("ok", "sent", "partial"))
        self.assertFalse(self.writes)
        self.assertFalse(self.log)

    async def test_mixed_web_never_invokes_a_tool_or_an_action(self):
        result = await self.run_program(
            PAIR + [proposal("web_lookup", {"kind": "fact", "query": "public"}, "web")]
        )
        self.assertEqual([r["status"] for r in result], ["one_command_at_a_time"] * 3)
        self.assertFalse(self.log)
        self.assertFalse(self.writes)

    async def test_busy_viewing_has_no_early_effects(self):
        with self.house.reserve([theater.PEER]):
            result = await self.run_program(PAIR)
            self.assertEqual(result[0]["status"], "busy")
        self.assertFalse(self.writes)

    async def test_handled_word_order_and_startup(self):
        out = await self.run_program(
            list(reversed(PAIR)), "Turn off the movie and turn on the lights."
        )
        self.assertEqual([r["status"] for r in out], ["sent", "ok"])
        self.side = self.turn()
        self.points = [self.light]
        self.log = []
        self.use_start()
        self.result = dict(theater.OFF, status="sent", source="xbox")
        data = await self.explicit(
            ON,
            {"kind": "viewing", "action": "start", "source": "xbox"},
            words="Turn on the lights and start the Xbox.",
        )
        self.assertIn("view-start xbox off", self.log)
        self.assertEqual(self.writes[-1][0], "light")
        self.assertEqual(data["steps"][-1]["status"], "sent")

    async def test_cross_turn_and_bad_origin(self):
        await self.side.call("room_prepare", {"steps": [ON]})
        self.assertEqual(
            (await self.turn().call("room_run", {"indices": [0]}))["status"], "blocked"
        )
        self.side.origin = ("other", "other", "other")
        self.assertEqual(
            (await self.side.call("room_run", {"indices": [0]}))["status"], "blocked"
        )
        self.assertFalse(self.writes)


class StopwatchCase(unittest.IsolatedAsyncioTestCase):
    def test_room_clock_isolated_idempotent_no_drift(self):
        from room_program import Stopwatch

        watch = Stopwatch()
        with patch(
            "time.monotonic", side_effect=[5, 6, 9, 10, 13, 19, 20, 29, 30, 32, 33, 40]
        ):
            self.assertEqual(watch.call("Den", "start")["elapsed_seconds"], 0)
            self.assertEqual(watch.call("Hall", "status")["status"], "not_started")
            self.assertTrue(watch.call("den", "start")["already"])
            self.assertEqual(watch.call("Den", "lap")["lap_seconds"], 5)
            self.assertEqual(watch.call("Den", "lap")["lap_seconds"], 3)
            self.assertEqual(watch.call("Den", "pause")["elapsed_seconds"], 14)
            self.assertEqual(watch.call("Den", "status")["elapsed_seconds"], 14)
            self.assertEqual(watch.call("Den", "resume")["elapsed_seconds"], 14)
            self.assertEqual(watch.call("Den", "stop")["elapsed_seconds"], 15)
            self.assertEqual(watch.call("Den", "status")["elapsed_seconds"], 15)
            self.assertEqual(watch.call("Den", "reset")["elapsed_seconds"], 0)
            self.assertEqual(watch.call("Den", "status")["status"], "not_started")

    async def test_stopwatch_bound_to_paired_room(self):
        from live_tools import Tools
        from room_program import Stopwatch

        watch = Stopwatch()
        turn = NS(paired=asyncio.Event(), finished=asyncio.Event())
        a = Tools(None, None, turn, True, None, native=True, area="Den")
        a.enable_programs(watch)
        self.assertEqual(
            (await a.invoke("stopwatch", {"action": "start"}))["status"], "blocked"
        )
        turn.paired.set()
        self.assertEqual(
            (await a.invoke("stopwatch", {"action": "start", "room": "Hall"}))[
                "status"
            ],
            "invalid",
        )
        self.assertEqual(
            (await a.invoke("stopwatch", {"action": "start"}))["state"], "running"
        )
        self.assertEqual(
            (await a.invoke("stopwatch", {"action": "stop"}))["status"], "blocked"
        )
        self.assertFalse(a.sequence)
