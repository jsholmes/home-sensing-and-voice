"""Room changes with synthetic registries, no household activity."""

import sys
import types
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

# ruff: noqa: I001
# Load the synthetic HA package before importing its components.
from test_native_house import device
from fixture_house import voice_area as va
from fixture_house.gate import PairError
from fixture_house.home_runtime import House, HouseholdTurn
from fixture_house.household import Household

import home_tools
from live import LiveBridge
from live_session import area_instructions, instructions_for
from live_tools import Tools
from video_catalog import VideoCatalog


class Location(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.cfg = {
            "device_id": "pinned",
            "satellite_id": "assist_satellite.first",
            "pipeline_id": "paired",
        }
        self.policy = dict(
            self.cfg,
            follow_device_area=True,
            assigned_voice_pe=True,
            room="Hall",
            room_aliases={"Studio": "Study"},
            playback=True,
            apple_tvs={"Study": "a", "Hall": "b"},
            room_readings={"files": {"Studio": "reading"}},
        )
        self.device = NS(
            model="Home Assistant Voice PE",
            manufacturer="Nabu Casa",
            disabled_by=None,
            area_id="one",
        )
        self.satellite = NS(
            device_id="pinned", area_id=None, platform="esphome", disabled_by=None
        )
        self.run = NS(**self.cfg)
        self.peer = NS(available=True, _resolve_pipeline=lambda: "paired")
        helpers = types.ModuleType("homeassistant.helpers")
        helpers.device_registry = NS(
            async_get=lambda h: NS(async_get=lambda d: self.device)
        )
        helpers.entity_registry = NS(
            async_get=lambda h: NS(async_get=lambda e: self.satellite)
        )
        helpers.area_registry = NS(
            async_get=lambda h: NS(
                async_get_area=lambda a: NS(
                    name={"one": "Studio", "two": "Hall", "bad": "All"}[a]
                )
            )
        )
        self.enterContext(
            patch.dict(
                sys.modules,
                {
                    "homeassistant.helpers": helpers,
                    "homeassistant.components.assist_satellite.const": NS(
                        DATA_COMPONENT="peer"
                    ),
                },
            )
        )
        self.hass = NS(
            data={"peer": NS(get_entity=lambda s: self.peer)},
            states={
                "media_player.study": NS(state="idle", attributes={}),
                "media_player.hall": NS(state="playing", attributes={}),
            },
            services=NS(has_service=lambda *args: True),
        )
        self.base = House(self.hass, self.policy, lambda: None)
        self.enterContext(
            patch(
                "fixture_house.home_runtime.Assist",
                return_value=NS(context=NS(context=None)),
            )
        )
        self.enterContext(
            patch(
                "fixture_house.television.entities",
                side_effect=lambda h, d, r: ("media_player." + r.lower(), "remote.box"),
            )
        )

    def current(self):
        return va.source(self.hass, self.run, self.cfg, self.policy)

    def turn(self):
        origin = self.current()

        def check():
            if self.current() != origin:
                from fixture_house.home_model import Refusal

                raise Refusal("changed")

        house = self.base.for_origin(
            dict(self.policy, room=origin[2], device_id=origin[0]), check
        )
        player = lambda: {
            eid: (eid.split(".")[1].title(), state)
            for eid, state in self.hass.states.items()
        }
        legacy = Household(house.here, lambda: (), player, AsyncMock())
        house.points = lambda only=None: [
            device("light", "Lamp", room) for room in ("Study", "Hall")
        ]
        return HouseholdTurn(house, legacy, None, check)

    async def test_move_defaults_and_explicit_override(self):
        original = self.turn()
        for area, local, other in [("one", "Study", "Hall"), ("two", "Hall", "Study")]:
            self.device.area_id = area
            t = self.turn()
            self.assertIs(t.house.busy, self.base.busy)
            for tool in ("music", "television"):
                self.assertEqual(
                    (await t.call(tool, {"action": "status"}))["room"], local
                )
                self.assertEqual(
                    (await t.call(tool, {"action": "status", "room": other}))["room"],
                    other,
                )
            light = await t.call(
                "home_control",
                {"steps": [{"kind": "light", "action": "off"}], "preview": True},
            )
            self.assertEqual(light["targets"], 1)
            self.assertIn(local, str(light))
        self.assertEqual(
            (await original.call("television", {"action": "status"}))["status"],
            "changed",
        )

    async def test_unassigned_or_reserved_area_never_uses_prior_room(self):
        for area in (None, "bad"):
            self.device.area_id = area
            t = self.turn()
            self.assertEqual(t.house.here, "")
            for tool in ("music", "television"):
                self.assertNotEqual(
                    (await t.call(tool, {"action": "status"}))["status"], "ok"
                )
            self.assertEqual(
                (await t.call("television", {"action": "status", "room": "Hall"}))[
                    "room"
                ],
                "Hall",
            )
        self.device.area_id = "one"
        self.satellite.area_id = "two"
        self.assertEqual(self.current()[2], "")

    def test_future_pe_requires_explicit_selection_and_hardware(self):
        self.satellite.device_id = self.run.device_id = "a" * 32
        self.run.satellite_id = "assist_satellite.next"
        self.assertEqual(self.current()[2], "Study")
        self.peer._resolve_pipeline = lambda: None
        with self.assertRaises(PairError):
            self.current()
        self.peer._resolve_pipeline = lambda: "paired"
        self.device.model = "Other"
        with self.assertRaises(PairError):
            self.current()
        self.device.model = "Home Assistant Voice PE"
        self.policy["assigned_voice_pe"] = False
        with self.assertRaises(PairError):
            self.current()

    def test_temperature_alias_and_no_fallback(self):
        self.assertEqual(va.temperature_label("Study", self.policy), "Studio")
        self.assertEqual(va.temperature_label("Hall", self.policy), "")
        text = (
            instructions_for({}, ("Studio",))
            + home_tools.RULES
            + home_tools.VIDEO_RULES
        )
        for room, expected in (("Study", '"Studio"'), ("Hall", "null")):
            tools = NS(
                area=room, temperature_area=va.temperature_label(room, self.policy)
            )
            prompt = area_instructions(text, tools, ("Studio",))
            self.assertIn('"local_temperature_label": ' + expected, prompt)
            self.assertNotIn("last clearly identified", prompt)
            self.assertNotIn("Ask which TV", prompt)
            self.assertNotIn("Ask which room", prompt)
        self.policy["room_readings"]["files"]["Study"] = "other"
        self.assertEqual(va.temperature_label("Study", self.policy), "")

    async def test_bridge_defaults_local_only_when_paired(self):
        for tool, args in [
            ("television", {"action": "pause"}),
            ("video", {"action": "play_title", "query": "A Movie"}),
            ("video", {"action": "show_search", "query": "A Movie"}),
        ]:
            t = Tools(
                None,
                None,
                NS(trace=None),
                True,
                None,
                native=True,
                area="Study",
                video=VideoCatalog("unused", "offline", []),
            )
            t._exchange = AsyncMock(return_value={"status": "unavailable"})
            await t.invoke(tool, args)
            self.assertEqual(t._exchange.await_args.args[1]["room"], "here")
        legacy = Tools(None, None, None, True, None, native=True)
        self.assertEqual(
            (await legacy.invoke("television", {"action": "pause"}))["status"],
            "invalid",
        )

    def test_parallel_writes_only_for_independent_targets(self):
        from fixture_house.home_model import Refusal

        other = self.base.for_origin(dict(self.policy, room="Hall"), lambda: None)
        with self.base.reserve(["light.desk", "media_player.study"]):
            with other.reserve(["light.hall"]):
                self.assertEqual(len(self.base.busy), 3)
            with (
                self.assertRaisesRegex(Refusal, "busy"),
                other.reserve(["media_player.study", "light.hall"]),
            ):
                pass
            with (
                self.assertRaisesRegex(Refusal, "busy"),
                other.reserve(["scene.test"], scene=True),
            ):
                pass
        with other.reserve(["scene.test"], scene=True):
            with (
                self.assertRaisesRegex(Refusal, "busy"),
                self.base.reserve(["light.desk"]),
            ):
                pass
        self.assertFalse(self.base.busy)

    def test_non_primary_source_requires_paired_channel(self):
        bridge = object.__new__(LiveBridge)
        bridge.tls = True
        bridge.cfg = {
            "device": "anchor",
            "satellite": "assist_satellite.first",
            "follow_device_area": True,
            "assigned_voice_pe": True,
        }
        ctx = {
            "device_id": "a" * 32,
            "satellite_id": "assist_satellite.other",
            "native_assist": True,
            "voice_area": "Study",
        }
        self.assertIsNone(bridge.routed_origin(ctx, False))
        self.assertEqual(bridge.routed_origin(ctx, True)[2], "Study")
        with self.assertRaises(ValueError):
            bridge.routed_origin(dict(ctx, voice_area="bad\nvalue"), True)
        bridge.cfg["assigned_voice_pe"] = False
        with self.assertRaises(ValueError):
            bridge.routed_origin(ctx, True)
