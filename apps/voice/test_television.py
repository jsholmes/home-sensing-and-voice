"""Synthetic Apple TV tests. Never connect to a real player."""

import json
import sys
import types
import unittest
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import home_tools

pkg = types.ModuleType("tv_fixture")
pkg.__path__ = [
    str(Path(__file__).parent / "home_assistant/custom_components/jarvis_input")
]
sys.modules[pkg.__name__] = pkg
runtime = import_module("tv_fixture.home_runtime")
House, HouseholdTurn, is_write = runtime.House, runtime.HouseholdTurn, runtime.is_write


class Television(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.player = NS(
            state="playing",
            attributes={
                "app_name": "Example",
                "media_title": "Private movie",
                "source_list": ["Stream+", "Stream", "Cinema Now", "Other"],
            },
        )
        self.remote = NS(state="on", attributes={})
        self.calls = []
        self.policy = {
            "device_id": "sat",
            "room": "Study",
            "playback": True,
            "apple_tvs": {"Den": "abc"},
        }

        async def call(domain, service, data, **kwargs):
            self.calls.append((domain, service, data))
            if service == "media_pause":
                self.player.state = "paused"
            if service == "media_play":
                self.player.state = "playing"
            if service == "select_source":
                self.player.attributes["app_name"] = data["source"]

        self.hass = NS(
            services=NS(has_service=lambda *a: True, async_call=call),
            states={"media_player.box": self.player, "remote.box": self.remote},
        )
        self.house = House(self.hass, self.policy, lambda: None)

    def turn(self):
        with patch(
            "tv_fixture.home_runtime.Assist", return_value=NS(context=NS(context=None))
        ):
            return HouseholdTurn(self.house, AsyncMock(), None, lambda: None)

    async def ask(self, action, room="Den", **kw):
        with patch(
            "tv_fixture.television.entities",
            return_value=("media_player.box", "remote.box"),
        ):
            return await self.turn().call(
                "television", dict(room=room, action=action, **kw)
            )

    async def test_verified_tv_binding_and_catalog_drift(self):
        self.policy["follow_device_area"] = True
        self.player.attributes["source_list"].append("Max")
        opened = await self.ask("open_app", app="HBO")
        self.assertEqual(opened["_source"], "Max")
        self.assertEqual(opened["_area"], "Den")
        stamp = opened["_binding"]
        self.assertTrue(
            (await self.ask("open_app", app="HBO Max", _expect=stamp))["already"]
        )
        self.assertEqual((await self.ask("pause", _expect=stamp))["status"], "changed")
        self.player.attributes["source_list"].append("HBO Max")
        self.assertEqual(
            (await self.ask("open_app", app="HBO", _expect=stamp))["status"],
            "ambiguous",
        )
        self.assertEqual(len(self.calls), 1)
        self.player.attributes["source_list"].remove("HBO Max")
        self.policy["apple_tvs"]["Den"] = "different"
        self.assertEqual(
            (await self.ask("open_app", app="HBO", _expect=stamp))["status"], "changed"
        )
        self.assertEqual(len(self.calls), 1)
        self.assertNotIn("_binding", await self.ask("wake"))

    async def test_transport(self):
        for action, want in (("pause", "media_pause"), ("resume", "media_play")):
            self.assertEqual((await self.ask(action))["status"], "ok")
            self.assertEqual(
                self.calls[-1],
                ("media_player", want, {"entity_id": "media_player.box"}),
            )
        for action in ("skip_forward", "skip_backward"):
            self.assertEqual((await self.ask(action))["status"], "sent")
            self.assertEqual(
                self.calls[-1],
                (
                    "remote",
                    "send_command",
                    {"entity_id": "remote.box", "command": [action]},
                ),
            )

    async def test_explicit_wake_and_room_scope(self):
        self.player.state = "off"
        self.house.policy["follow_device_area"] = True
        self.house.here = "Den"
        self.assertEqual((await self.ask("wake", room="here"))["status"], "sent")
        self.assertEqual(
            self.calls,
            [
                (
                    "remote",
                    "send_command",
                    {"entity_id": "remote.box", "command": ["wakeup"]},
                )
            ],
        )
        self.assertEqual(
            (await self.ask("wake", room="Study"))["status"], "not_configured"
        )
        self.assertEqual(
            (await self.ask("wake", command="suspend"))["status"], "invalid"
        )
        self.assertEqual((await self.ask("pause"))["status"], "unavailable")
        self.remote.state = "off"
        self.assertEqual((await self.ask("wake"))["status"], "unavailable")
        self.assertEqual(len(self.calls), 1)

    async def test_search_apps_is_read_only_and_store_requires_separate_open(self):
        self.player.attributes["source_list"] += ["Demo", "App Store"]
        self.assertFalse(is_write("television", {"action": "find_app"}))
        self.assertEqual(
            await self.ask("find_app", app="Demo TV"),
            dict(status="ok", installed=False, store_available=True),
        )
        self.assertTrue((await self.ask("find_app", app="Demo"))["installed"])
        self.assertEqual(
            await self.ask("open_app", app="Demo TV"),
            dict(status="not_found", store_available=True),
        )
        self.assertEqual(
            (await self.ask("open_store", app="Demo TV"))["status"], "invalid"
        )
        self.assertFalse(self.calls)
        self.assertEqual((await self.ask("open_store"))["status"], "ok")
        self.assertEqual(
            self.calls,
            [
                (
                    "media_player",
                    "select_source",
                    {"entity_id": "media_player.box", "source": "App Store"},
                )
            ],
        )
        self.player.attributes["source_list"].remove("App Store")
        self.assertEqual((await self.ask("open_store"))["status"], "not_found")
        self.assertEqual(len(self.calls), 1)

    async def test_catalog(self):
        got = await self.ask("open_app", app="stream plus")
        self.assertEqual(got["status"], "ok")
        self.assertEqual(
            self.calls,
            [
                (
                    "media_player",
                    "select_source",
                    {"entity_id": "media_player.box", "source": "Stream+"},
                )
            ],
        )
        self.assertEqual((await self.ask("open_app", app="CinemaNow"))["status"], "ok")
        self.player.attributes["source_list"].append("Stream Plus")
        self.assertEqual(
            (await self.ask("open_app", app="Stream+"))["status"], "ambiguous"
        )
        self.assertEqual(
            (await self.ask("open_app", app="Cinema"))["status"], "not_found"
        )
        self.assertEqual(len(self.calls), 2)

    async def test_rejections(self):
        for room in ["here", "all", "Bedroom", ""]:
            self.assertNotIn((await self.ask("pause", room))["status"], ("ok", "sent"))
        for args in [
            {"action": "open_app", "app": "https://example.invalid"},
            {"action": "pause", "app": "Example"},
            {"action": "select"},
            {"action": "open_app"},
            {"action": "pause", "entity_id": "media_player.other"},
        ]:
            self.assertNotIn((await self.ask(**args))["status"], ("ok", "sent"))
        self.player.state = "unavailable"
        self.assertEqual((await self.ask("pause"))["status"], "unavailable")
        self.assertFalse(self.calls)

    async def test_playback_progress_is_current_numeric_and_private(self):
        from datetime import datetime, timedelta, timezone

        now = datetime.now(timezone.utc)
        self.player.attributes.update(
            media_position=450,
            media_duration=1200,
            media_position_updated_at=now - timedelta(seconds=10),
        )
        r = await self.ask("status")
        self.assertIn(r["remaining_seconds"], (739, 740))
        self.assertTrue(r["estimated"])
        self.assertNotIn("Private", json.dumps(r))
        self.player.state = "paused"
        r = await self.ask("status")
        self.assertEqual(r["remaining_seconds"], 750)
        self.assertFalse(r["estimated"])
        self.assertFalse(self.calls)

    async def test_timeline_withheld_on_bad_metadata(self):
        from datetime import datetime, timedelta, timezone

        now = datetime.now(timezone.utc)
        for pos, age in [
            (1, 300),
            (1, -25),
            (False, 0),
            (-1, 0),
            (1201, 0),
            (float("nan"), 0),
            (float("inf"), 0),
            (1190, 25),
        ]:
            self.player.attributes.update(
                media_position=pos,
                media_duration=1200,
                media_position_updated_at=now - timedelta(seconds=age),
            )
            r = await self.ask("status")
            self.assertNotIn("remaining_seconds", r)
        self.player.state = "idle"
        self.player.attributes.update(
            media_position=50, media_duration=1200, media_position_updated_at=now
        )
        self.assertNotIn("remaining_seconds", await self.ask("status"))

    async def test_status_and_latch(self):
        with patch(
            "tv_fixture.television.entities",
            return_value=("media_player.box", "remote.box"),
        ):
            turn = self.turn()
            result = await turn.call("television", {"action": "status", "room": "Den"})
            self.assertEqual(result["state"], "playing")
            self.assertNotIn("Private", json.dumps(result))
            self.assertNotIn("Stream", json.dumps(result))
            self.assertEqual(
                (await turn.call("television", {"action": "pause", "room": "Den"}))[
                    "status"
                ],
                "ok",
            )
            self.assertEqual(
                (await turn.call("music", {"action": "resume"}))["status"], "blocked"
            )
        self.assertEqual(len(self.calls), 1)

    def test_schema(self):
        spec = next(
            s["parameters"] for s in home_tools.SPECS if s["name"] == "television"
        )
        self.assertFalse(home_tools.validate(spec, {"action": "pause"}))
        self.assertFalse(
            home_tools.validate(spec, {"action": "turn_off", "room": "Den"})
        )
        for action in [
            "pause",
            "resume",
            "open_app",
            "skip_forward",
            "skip_backward",
            "wake",
            "status",
        ]:
            args = {"action": action, "room": "Den"}
            if action == "open_app":
                args["app"] = "Example"
            self.assertTrue(home_tools.validate(spec, args))
            for write in (is_write, home_tools.writes):
                self.assertEqual(write("television", args), action != "status")
