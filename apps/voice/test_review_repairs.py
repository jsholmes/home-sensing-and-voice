"""Feedback regressions. No providers, recordings, devices or real actions."""

import json
import sys
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

from wyoming.event import Event

import live_tools
import test_native_house  # registers the pure fixture package
import turn_assessment as quality
from diagnostics import Record
from live import Turn
from live_session import generate, tool_outputs
from test_household import Household, snapshot
from test_live import Provider
from test_paired_tools import call
from test_room_skills import Plan, receipt


def trace(n=1):
    r = Record(None, n, "sample", time.monotonic(), "fake", "fake", n > 1)
    r.input("A synthetic question", "complete")
    r.output("reply", "A synthetic response", True)
    return r


class PairedReplies(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.turn = Turn(1, True, False)
        self.turn.trace = trace()
        self.tools = live_tools.Tools(None, None, self.turn, True, None, native=True)
        self.sent = []
        self.handler = AsyncMock()

        async def write(ev, _):
            self.sent.append(ev.data)

        async def read(_):
            req = self.sent[-1]
            result = await self.handler(req["name"], req["args"])
            return Event(
                type="paired-result",
                data={"seq": req["seq"], "turn": req["turn"], "result": result},
            )

        self.enterContext(patch.object(live_tools, "async_write_event", write))
        self.enterContext(patch.object(live_tools, "async_read_event", read))


class LightReplyTests(PairedReplies):
    async def light_reply(self, action, result):
        self.tools.area = "Fixture A"
        self.handler.return_value = result
        peer = Provider()
        args = {"steps": [dict(kind="light", action=action, room="here")]}
        peer.done([call("home_control", args=args)])
        peer.delta()
        peer.done()
        await generate(
            peer,
            {},
            self.turn.offer,
            self.turn.mark,
            tools=self.tools,
            background="The lights showed as on earlier.",
        )
        self.handler.assert_awaited_once_with("home_control", args)
        self.assertNotIn("_binding", str(peer.sent))
        self.assertEqual(peer.sent[-1]["response"]["tool_choice"], "none")
        return peer.sent[-1]["response"]

    async def test_light_command_reports_only_verified_state(self):
        result = receipt(Plan("Fixture A", "light", "on", ("Fixture A",)))
        result["steps"][0]["name"] = "Untrusted label"
        reply = await self.light_reply("on", result)
        self.assertIn(
            'Speak exactly "The light shows as on." and nothing else.',
            reply["instructions"],
        )
        self.assertNotIn("Untrusted label", reply["instructions"])
        self.assertEqual(reply["tools"], [])

    async def test_current_group_readback_supersedes_history(self):
        result = receipt(Plan("Fixture A", "light", "off", ("Fixture A",)))
        result.update(targets=3, confirmed=3)
        result["steps"][0].update(targets=3, sent=3, confirmed=3)
        reply = await self.light_reply("off", result)
        self.assertIn('Speak exactly "The lights show as off."', reply["instructions"])

    async def test_partial_lighting_keeps_the_individual_results(self):
        step = dict(
            kind="light", action="off", room="Fixture A", targets=2, sent=2, confirmed=1
        )
        result = dict(status="partial", targets=2, confirmed=1, steps=[step])
        reply = await self.light_reply("off", result)
        self.assertNotIn("Speak exactly", reply["instructions"])
        self.assertIn("distinguish exactly what was confirmed", reply["instructions"])
        self.assertIn("without guessing a cause", reply["instructions"])

    async def test_ok_for_a_different_action_is_not_confirmation(self):
        result = receipt(Plan("Fixture A", "light", "off", ("Fixture A",)))
        reply = await self.light_reply("on", result)
        self.assertNotIn("Speak exactly", reply["instructions"])


class AppReplyTests(PairedReplies):
    async def tv_reply(self, action, result):
        tools = live_tools.Tools(
            None, None, self.turn, True, None, native=True, area="Fixture A"
        )
        tools.enable_programs()
        args = {"action": action}
        if action == "open_app":
            args["app"] = "Orbit"
        self.handler.return_value = result
        peer = Provider()
        peer.done([call("television", args=args)])
        peer.delta()
        peer.done()
        await generate(peer, {}, self.turn.offer, self.turn.mark, tools=tools)
        self.handler.assert_awaited_once_with("television", dict(args, room="here"))
        self.handler.reset_mock()
        reply = peer.sent[-1]["response"]
        self.assertEqual(reply["tool_choice"], "none")
        return reply

    async def test_bare_receipts_constrain_evidence_but_leave_voice_to_model(self):
        for action in ("open_app", "open_store", "skip_forward"):
            with self.subTest(action=action):
                reply = await self.tv_reply(action, {"status": "sent"})
                self.assertIn("cannot confirm the result", reply["instructions"])
                self.assertNotIn("Speak exactly", reply["instructions"])
                self.assertEqual(reply["tools"], [])

    async def test_other_receipts_keep_their_own_evidence(self):
        for result in (
            {"status": "ok"},
            {"status": "ok", "already": True},
            {"status": "not_found"},
            {"status": "unconfirmed"},
            {"status": "sent", "dispatched": False},
        ):
            reply = await self.tv_reply("open_app", result)
            self.assertNotIn("cannot confirm the result", reply["instructions"])


class PlaybackTests(PairedReplies):
    async def test_group_refusal_reads_same_room_without_touching_speakers(self):
        group = ["media_player.example", "media_player.other"]
        players = Mock(
            side_effect=[
                snapshot(state="paused", group=group),
                snapshot(state="playing", group=group, media_title="PRIVATE"),
            ]
        )
        effect = AsyncMock()
        house = Household("Zone A", list, players, effect, allow_playback=True)
        self.handler = house.call
        request = {"action": "pause", "room": "Zone A"}
        answers = [
            v
            async for v in tool_outputs(
                {},
                [call("music", args=request)],
                self.tools,
                (),
                set(),
                self.turn.trace,
            )
        ]
        self.assertEqual(len(answers), 1)
        self.assertEqual(
            [m["args"] for m in self.sent],
            [request, {"action": "status", "room": "Zone A"}],
        )
        self.assertEqual([m["seq"] for m in self.sent], [1, 2])
        self.assertEqual(players.call_count, 2)
        effect.assert_not_awaited()
        self.assertTrue(self.tools.used)
        calls = self.turn.trace.data["calls"]
        self.assertEqual(
            [item["layer"] for item in calls], ["model", "adapter", "adapter"]
        )
        self.assertEqual(calls[1]["result"], {"status": "grouped"})
        result = calls[0]["result"]
        self.assertEqual(result["status"], "grouped")
        self.assertIs(result["command_sent"], False)
        self.assertEqual(
            result["playback"], {"status": "ok", "state": "playing", "grouped": True}
        )
        self.assertNotIn("PRIVATE", json.dumps(calls))
        self.assertNotIn("PRIVATE", str(answers))
        evidence = quality.evidence(self.turn.trace.data)["calls"]
        self.assertEqual([v["action"] for v in evidence], ["pause", "pause", "status"])
        self.assertEqual([v["status"] for v in evidence], ["grouped", "grouped", "ok"])
        self.assertEqual(evidence[-1]["playback_state"], "playing")
        self.assertNotIn("Zone A", str(evidence))
        self.assertEqual(
            await self.tools.invoke("music", request), {"status": "blocked"}
        )
        self.assertEqual(len(self.sent), 2)

    def test_group_status_is_specific_to_completed_music_controls(self):
        for name, action, state, result, expected in (
            ("music", "stop", "returned", "grouped", "grouped"),
            ("music", "pause", "interrupted", "grouped", "interrupted"),
            ("music", "pause", "returned", "grouped PRIVATE", "other"),
            ("music", "status", "returned", "grouped", "other"),
            ("home_status", "stop", "returned", "grouped", "other"),
        ):
            row = trace()
            c = row.begin(name, {"action": action}, "adapter")
            row.end(c, {"status": result, "group": "PRIVATE"}, state=state)
            evidence = quality.evidence(row.data)["calls"]
            self.assertEqual(evidence[0]["status"], expected)
            self.assertNotIn("PRIVATE", str(evidence))

    async def test_sent_or_uncertain_read_does_not_overclaim(self):
        for status in ("sent", "unconfirmed"):
            self.sent.clear()
            tools = live_tools.Tools(None, None, self.turn, True, None)
            self.handler.side_effect = [
                {"status": status, "room": "Do not redirect"},
                {
                    "status": "ok",
                    "state": "paused",
                    "grouped": False,
                    "artist": "PRIVATE",
                },
            ]
            result = await tools.invoke("music", {"action": "stop"})
            self.assertEqual(result["status"], status)
            self.assertNotIn("command_sent", result)
            self.assertEqual(result["playback"]["state"], "paused")
            self.assertEqual(self.sent[-1]["args"], {"action": "status"})
            self.assertNotIn("PRIVATE", str(result))

    async def test_unknown_or_broken_read_is_not_success(self):
        for bad in (
            {"status": "unknown_room"},
            {"status": "ok", "state": "bogus"},
            OSError(),
        ):
            self.sent.clear()
            tools = live_tools.Tools(None, None, self.turn, True, None)
            self.handler.side_effect = [{"status": "grouped"}, bad]
            result = await tools.invoke("music", {"action": "pause", "room": "here"})
            self.assertEqual(
                result,
                {
                    "status": "grouped",
                    "command_sent": False,
                    "playback": {"status": "unavailable"},
                },
            )
            self.assertEqual(len(self.sent), 2)
            self.assertTrue(tools.used)

    async def test_no_retry_on_broken_channel_and_no_extra_read_for_other_actions(self):
        for action, result in [
            ("pause", OSError()),
            ("pause", {"status": "ok"}),
            ("play", {"status": "sent"}),
            ("pause", {"status": "unknown_room"}),
            ("status", {"status": "grouped"}),
        ]:
            self.sent.clear()
            tools = live_tools.Tools(None, None, self.turn, True, None)
            self.handler.side_effect = [result]
            await tools.invoke("music", {"action": action})
            self.assertEqual(len(self.sent), 1)

    async def test_budget_and_broad_room_never_expand(self):
        for room, seq in (("here", 4), ("the ALL rooms!", 0), ("everywhere", 0)):
            self.sent.clear()
            tools = live_tools.Tools(None, None, self.turn, True, None)
            tools.sequence = seq
            self.handler.return_value = {"status": "grouped"}
            result = await tools.invoke("music", {"action": "pause", "room": room})
            self.assertEqual(len(self.sent), 1)
            self.assertIs(result["command_sent"], False)
            self.assertNotIn("playback", result)


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.config = NS(domain="met", data={"track_home": True, "secret": "PRIVATE"})
        self.hass = NS(
            config=NS(latitude=12.345, longitude=-33.123),
            config_entries=NS(async_get_entry=Mock(return_value=self.config)),
        )
        self.policy = {
            "weather_area": {
                "label": "Example district",
                "latitude": 12.34,
                "longitude": -33.12,
            }
        }
        self.entry = NS(platform="met", config_entry_id="PRIVATE")

    def source(self):
        from fixture_house.home_graph import weather_source

        return weather_source(self.hass, self.entry, self.policy)

    def test_real_snapshot_uses_registered_integration_never_entity_claims(self):
        from fixture_house.home_graph import snapshot as collect

        entry = NS(
            **vars(self.entry),
            entity_id="weather.fixture",
            id="PRIVATE",
            area_id=None,
            disabled_by=None,
            device_id=None,
            aliases=(),
            name="Site",
            original_name="Site",
            device_class=None,
            original_device_class=None,
        )
        registry = NS(entities={"fixture": entry})
        state = NS(state="cloudy", attributes={"temperature": 4, "provider": "PRIVATE"})
        self.hass.states = {entry.entity_id: state}
        reg = NS(async_get=lambda _: registry)
        modules = {
            "homeassistant.components": NS(scene=None),
            "homeassistant.components.homeassistant": NS(
                async_should_expose=lambda *_: True
            ),
            "homeassistant.helpers": NS(
                area_registry=reg, device_registry=reg, entity_registry=reg
            ),
        }
        with patch.dict(sys.modules, modules):
            points = collect(self.hass, self.policy)
        result = test_native_house.inspect_house(
            points, {"topic": "weather"}, "Fixture A", {}
        )
        self.assertEqual(result["devices"][0].get("provider"), "Met.no")
        self.assertEqual(result["devices"][0].get("area_label"), "Example district")
        self.assertNotIn("PRIVATE", str(result))

    def test_forecast_origin_only_no_coordinates(self):
        point = test_native_house.as_point(
            eid="weather.fixture",
            platform="met",
            room="",
            name="Site",
            friendly="Site",
            device_class=None,
            state="cloudy",
            attributes={
                "temperature": 8,
                "location_scope": "PRIVATE",
                "provider": "PRIVATE",
                "latitude": 12.345,
                "longitude": -33.123,
            },
            house=True,
        )
        point.attrs.update(self.source())
        response = test_native_house.inspect_house(
            [point], {"topic": "weather"}, "Example", {}
        )
        self.assertEqual(
            response["devices"],
            [
                {
                    "name": "Site",
                    "state": "cloudy",
                    "temperature": 8,
                    "provider": "Met.no",
                    "source_type": "forecast",
                    "location_scope": "home",
                    "area_label": "Example district",
                }
            ],
        )
        r = trace()
        r.end(r.begin("home_status", {"topic": "weather"}, "adapter"), response)
        summary = quality.evidence(r.data)
        self.assertIs(summary["calls"][0]["home_forecast"], True)
        self.assertEqual(summary["calls"][0]["provider"], "Met.no")
        self.assertNotIn("Example district", str(summary))
        self.assertNotIn("area_in_reply", summary["calls"][0])
        r.data["assistant"][0]["text"] = "A forecast for the Example District."
        matched = quality.evidence(r.data)["calls"][0]
        self.assertIs(matched["area_in_reply"], True)
        self.assertNotIn("Example", str(matched))
        r.data["assistant"][0]["text"] = "A forecast for Another Example Districtville."
        self.assertNotIn("area_in_reply", quality.evidence(r.data)["calls"][0])

    def test_no_attribution_from_label_or_other_configuration(self):
        for entry in (None, NS(domain="other", data={"track_home": True})):
            self.hass.config_entries.async_get_entry.return_value = entry
            self.assertEqual(self.source(), {})
        self.hass.config_entries.async_get_entry.return_value = self.config
        self.config.data = {"track_home": False}
        self.assertEqual(
            self.source(), {"provider": "Met.no", "source_type": "forecast"}
        )
        self.entry.platform = "other"
        self.assertEqual(self.source(), {})

    def test_area_requires_verified_proximity_and_safe_label(self):
        for override in (
            {"latitude": 2},
            {"label": "123 Private Road"},
            {"label": "Go\naway"},
            {"latitude": True},
            {"longitude": float("nan")},
        ):
            self.policy["weather_area"].update(override)
            self.assertNotIn("area_label", self.source())
            self.setUp()
        self.hass.config.longitude = -34
        self.assertNotIn("area_label", self.source())


class ContextTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_temporal_weather_flag_across_intervening_turn(self):
        first, second, third = [trace(i) for i in (1, 2, 3)]
        first.end(
            first.begin("home_status", {"topic": "weather"}, "adapter"),
            {"status": "ok", "devices": [{"temperature": 11, "name": "PRIVATE"}]},
        )
        first.data["user"]["text"] = "PRIVATE"
        for r in (first, second, third):
            r.finish("answer_written", None, {}, False)
        from turn_assessment import recent_weather

        self.assertTrue(recent_weather(third, [first, second]))
        for target, key, value in (
            (first, "session", "other"),
            (first, "outcome", "denied"),
            (second, "followup_decision", "DROP"),
            (third, "followup", False),
            (second, "sequence", 42),
        ):
            old = target.data.get(key, "KEEP")
            target.data[key] = value
            self.assertFalse(recent_weather(third, [first, second]))
            target.data[key] = old
        first.wall -= 121
        self.assertFalse(recent_weather(third, [first, second]))
