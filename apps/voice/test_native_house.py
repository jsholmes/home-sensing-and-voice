"""Fictional devices. No Core, external services, recordings or credentials."""

import json
import sys
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

# ruff: noqa: E402
# Use a local namespace to exercise the adapter without loading Home Assistant.
pkg = types.ModuleType("fixture_house")
pkg.__path__ = [
    str(Path(__file__).parent / "home_assistant/custom_components/jarvis_input")
]
sys.modules["fixture_house"] = pkg
from fixture_house.home_actions import compile_step, confirmed, outcome
from fixture_house.home_assist import shopping_input, timer_input, timer_result
from fixture_house.home_graph import as_point
from fixture_house.home_model import (
    Point,
    Refusal,
    Review,
    idle_lights,
    inspect_house,
    normalize,
    plan,
    summarize_history,
)
from fixture_house.home_runtime import House, HouseholdTurn

import home_tools
from live import Turn
from live_session import tool_outputs
from live_tools import Tools


def device(
    domain,
    label,
    room="Fixture A",
    state="off",
    kind="light",
    platform="lutron",
    **attrs,
):
    return Point(
        domain + "." + normalize(room + " " + label).replace(" ", "_"),
        kind,
        room,
        label,
        state,
        attrs,
        platform,
        True,
    )


def fixture():
    return [
        device("light", "Desk", dimmable=True),
        device("light", "Table 01", state="on", dimmable=True),
        device("light", "Desk", "Fixture B", dimmable=True),
        device("fan", "Ceiling", kind="fan", speed=True),
        device("cover", "Fabric", kind="shade", position=True, state="open"),
        device(
            "cover", "Cover 1", kind="pool", state="unknown", platform="intellicenter"
        ),
        device("scene", "Soft", kind="scene", state="unknown"),
        device("binary_sensor", "Motion", state="on", kind="occupancy"),
    ]


class BoundaryTests(unittest.TestCase):
    def setUp(self):
        self.points = fixture()

    def make(self, *steps):
        return plan(self.points, list(steps), "Fixture A", {})

    def test_three_identical_room_shade_requests_are_one_action(self):
        close = dict(kind="shade", action="close", room="here")
        self.assertEqual(self.make(close, close, close), self.make(close))
        with self.assertRaises(Refusal):
            self.make(close, {**close, "action": "open"})
        with self.assertRaises(Refusal):
            self.make(close, {**close, "name": "Fabric"})

    def test_local_weather_uses_unassigned_station(self):
        station = as_point(
            eid="weather.fixture",
            platform="fixture",
            room="",
            name="Station",
            friendly="Station",
            device_class=None,
            state="rainy",
            attributes={"temperature": 14, "temperature_unit": "°C", "secret": "x"},
            house=True,
        )
        for room in ("here", "Home", "outside", "this room", "the house"):
            with self.subTest(room=room):
                result = inspect_house(
                    [station], {"topic": "weather", "room": room}, "Fixture A", {}
                )
                self.assertEqual(result["status"], "ok")
                self.assertNotIn("room", result)
                self.assertEqual(
                    result["devices"],
                    [
                        {
                            "name": "Station",
                            "state": "rainy",
                            "temperature": 14,
                            "temperature_unit": "°C",
                        }
                    ],
                )

    def test_site_weather_fallback_respects_scope(self):
        def read(points, **kw):
            return inspect_house(
                points, {"topic": "weather", "room": "here", **kw}, "Fixture A", {}
            )

        def station(name, room="", state="windy", **attrs):
            return device("weather", name, room, kind="weather", state=state, **attrs)

        site, other = station("Main"), station("Remote", "Fixture B")
        self.assertEqual(read([site, other])["total"], 1)
        nearby = station("Nearby", "Fixture A")
        self.assertEqual(read([site, nearby])["devices"][0]["name"], "Nearby")
        for points, request, reason in (
            ([site], {"room": "Elsewhere"}, "unknown_room"),
            ([site], {"room": "Fixture A"}, "unknown_room"),
            ([other], {}, "unknown_room"),
            ([site], {"room": None}, "invalid"),
            ([site], {"name": "Missing"}, "not_found"),
            ([site, station("Second")], {}, "ambiguous"),
            ([station("Archive", history_only=True)], {}, "not_configured"),
            ([device("light", "Bulb", "")], {"topic": "light"}, "unknown_room"),
        ):
            with (
                self.subTest(reason=reason, request=request),
                self.assertRaisesRegex(Refusal, reason),
            ):
                read(points, **request)
        named = read([site, station("Second")], name="Second")
        self.assertEqual(named["devices"][0]["name"], "Second")
        private = Point(
            "weather.hidden",
            "weather",
            "",
            "Hidden",
            "sunny",
            {},
            "fixture",
            False,
            allowed=False,
        )
        with self.assertRaisesRegex(Refusal, "unknown_room"):
            read([private])
        offline = read([station("Old", state="unavailable", temperature=22)])
        self.assertNotIn("temperature", offline["devices"][0])

    def test_isolated_targets(self):
        steps = self.make(
            dict(kind="light", action="set", value=42),
            dict(kind="shade", action="close"),
        )
        self.assertEqual([len(s.targets) for s in steps], [2, 1])
        self.assertFalse(any(s.review for s in steps))
        self.assertEqual(steps[1].targets[0].platform, "lutron")
        self.assertEqual(
            self.make(dict(kind="light", action="on", name="table one"))[0]
            .targets[0]
            .name,
            "Table 01",
        )

    def test_review(self):
        self.assertTrue(
            self.make(dict(kind="light", action="off", room="all"))[0].review
        )
        self.assertTrue(
            self.make(dict(kind="scene", action="activate", name="Soft"))[0].review
        )

    def test_mixed_dimmer_room(self):
        self.points.append(device("light", "Fixed", dimmable=False))
        step = self.make(dict(kind="light", action="set", value=50))[0]
        self.assertEqual(len(step.targets), 2)
        self.assertEqual(step.fixed, ("Fixed",))
        self.assertEqual(
            outcome([step], {}, set())["steps"][0]["fixed_lights_unchanged"], 1
        )
        with self.assertRaisesRegex(Refusal, "not_dimmable"):
            self.make(dict(kind="light", action="set", name="Fixed", value=50))

    def test_reject_untrusted(self):
        for step in [
            dict(kind="light", action="on", room="no such place"),
            dict(kind="light", action="set", value=True),
            dict(kind="light", action="set", value=120),
            dict(kind="light", action="on", entity_id="light.other"),
            dict(kind="pool", action="close", name="Cover 1"),
            dict(kind="scene", action="activate"),
            dict(kind="light", action="open"),
            dict(kind="light", action="on", room=""),
            dict(kind="switch", action="on", name="indicator"),
        ]:
            with self.subTest(step=step), self.assertRaises(Refusal):
                self.make(step)

    def test_ambiguous(self):
        self.points.append(device("light", "Desk!"))
        with self.assertRaises(Refusal):
            self.make(dict(kind="light", action="on", name="Desk"))

    def test_projection(self):
        result = inspect_house(
            self.points, {"topic": "light", "room": "all"}, "Fixture A", {}
        )
        self.assertEqual(result["on"], 1)
        self.assertNotIn("Table", str(result))
        self.assertNotIn("light.", str(result))

    def test_whole_plan_rejects_before_effect(self):
        with self.assertRaisesRegex(Refusal, "overlap"):
            self.make(
                dict(kind="light", action="off"),
                dict(kind="light", action="on", name="Desk"),
            )
        with self.assertRaisesRegex(Refusal, "unknown_room"):
            self.make(
                dict(kind="light", action="off"),
                dict(kind="fan", action="on", room="Hidden"),
            )
        with self.assertRaisesRegex(Refusal, "invalid"):
            self.make(*[dict(kind="light", action="on")] * 7)

    def test_review_expires_and_is_consumed_once(self):
        approval = Review()
        steps = self.make(dict(kind="scene", name="Soft", action="activate"))
        token = approval.propose(steps, [], now=10)
        self.assertIsNotNone(approval.get(129))
        with self.assertRaisesRegex(Refusal, "review_pending"):
            approval.propose(steps, [], now=125)
        with self.assertRaisesRegex(Refusal, "expired"):
            approval.claim(token, now=130)
        other = approval.propose(steps, [], now=140)
        with self.assertRaisesRegex(Refusal, "expired"):
            approval.claim(token, now=150)
        self.assertEqual(approval.claim(other, now=151)[0], steps)
        self.assertIsNone(approval.get(152))

    def test_confirm_only_observed(self):
        step = self.make(dict(kind="light", action="set", name="Desk", value=100))[0]
        p = step.targets[0]
        self.assertFalse(confirmed(step, p))
        self.assertEqual(compile_step(step)[0].data, {"brightness_pct": 100})
        self.assertEqual(outcome([step], {p.eid: p}, {p.eid})["status"], "sent")
        after = device("light", "Desk", state="on", level=100)
        self.assertEqual(outcome([step], {p.eid: after}, {p.eid})["status"], "ok")
        self.assertEqual(
            outcome([step], {p.eid: after}, set(), True)["status"], "unconfirmed"
        )
        self.assertEqual(
            compile_step(self.make(dict(kind="shade", action="set", value=5))[0])[
                0
            ].service,
            "set_cover_position",
        )

    def test_history_is_not_a_new_observation(self):
        p = self.points[-1]
        now = datetime.now(timezone.utc)
        history = {p.eid: [(now - timedelta(hours=2), "on"), (now, "off")]}
        res = summarize_history(
            [p], history, 5, lambda t: t.isoformat(), now - timedelta(minutes=5)
        )
        self.assertNotIn("last_active", str(res))
        self.assertEqual(res["recent"][0]["changes"], 1)
        self.assertNotIn(p.eid, str(res))

    def test_no_activity_requires_evidence(self):
        p = device("binary_sensor", "Presence", kind="occupancy", state="off")
        pts = [self.points[1], p]
        now = datetime.now(timezone.utc)
        start = now - timedelta(minutes=30)
        for series, expected in (
            ([], False),
            ([(now, "off")], False),
            ([(start, "unknown"), (now, "off")], False),
            ([(start, "on"), (now, "off")], False),
            ([(start, "off")], True),
        ):
            result = idle_lights(pts, {p.eid: series}, start, 30)
            self.assertEqual(
                "Fixture A" in result["lights_on_with_no_activity_reported"], expected
            )
        no_data = idle_lights(pts, {}, start, 30)
        self.assertEqual(no_data["lights_on_without_full_coverage"], {"Fixture A": 1})

    def test_home_projection(self):
        attrs = {
            "access_token": "SENSITIVE",
            "entity_picture": "SENSITIVE",
            "friendly_name": "Unit",
        }

        def read(domain, platform, dc, name="Unit", **extra):
            return as_point(
                eid=domain + ".test",
                platform=platform,
                room="Study",
                name=name,
                friendly=name,
                device_class=dc,
                state="on",
                attributes={**attrs, **extra},
                house=True,
            )

        cam = read("camera", "sample", None)
        self.assertNotIn(
            "SENSITIVE", str(inspect_house([cam], dict(topic="camera"), "Study", {}))
        )
        pool = read("cover", "intellicenter", "shade")
        self.assertEqual(pool.kind, "pool")
        self.assertTrue(pool.attrs["local_only"])
        self.assertIsNone(read("switch", "lutron", None, keypad="A"))
        self.assertIsNone(read("light", "esphome", "light"))
        self.assertIsNone(read("sensor", "fixture", "timestamp"))
        self.assertTrue(
            read(
                "light", "lutron", "light", supported_color_modes=["brightness"]
            ).attrs["dimmable"]
        )
        disposal = read("switch", "lutron", None, "Waste disposal")
        with self.assertRaisesRegex(Refusal, "local_control_required"):
            plan(
                [disposal],
                [dict(kind="switch", name="Waste disposal", action="on")],
                "Study",
                {},
            )
        self.assertEqual(read("switch", "lutron", None, "Exhaust Fan").kind, "fan")
        self.assertEqual(read("binary_sensor", "demo", "occupancy").kind, "occupancy")
        self.assertTrue(
            read("sensor", "file", None, "Study temperature").attrs["history_only"]
        )
        self.assertEqual(
            read("sensor", "demo", "power", name="Total power").state, "unknown"
        )
        self.assertNotIn("SENSITIVE", str(cam))

    def test_speaker(self):
        self.points.extend(
            device(
                "media_player",
                "Player",
                room=r,
                kind="speaker",
                state="idle",
                platform="sonos",
                volume=18,
                grouped=False,
            )
            for r in ["Fixture A", "Fixture B"]
        )
        step = self.make(dict(kind="speaker", action="join", with_room="Fixture B"))[0]
        self.assertTrue(step.review)
        self.assertEqual(
            compile_step(step)[0].data, {"group_members": [self.points[-1].eid]}
        )
        for vol, review in ((15, False), (76, True)):
            step = self.make(dict(kind="speaker", action="volume", value=vol))[0]
            self.assertIs(step.review, review)
            self.assertEqual(compile_step(step)[0].data, {"volume_level": vol / 100})

    def test_only_countdowns_and_items(self):
        self.assertEqual(
            timer_input(dict(action="start", name="Pie", seconds=3661))[1],
            dict(name="Pie", hours=1, minutes=1, seconds=1),
        )
        for args in (
            dict(action="start", seconds=True),
            dict(action="cancel", seconds=1),
            dict(action="start", seconds=2, command="x"),
            dict(action="start", seconds=2, conversation_command="x"),
        ):
            with self.assertRaises(Refusal):
                timer_input(args)
        self.assertEqual(
            shopping_input(dict(action="add", item="fruit")), ("add", "fruit")
        )
        with self.assertRaises(Refusal):
            shopping_input(dict(action="buy", item="fruit"))
        res = timer_result(
            SimpleNamespace(
                original=SimpleNamespace(
                    speech_slots={
                        "timers": [
                            dict(
                                name="Cake",
                                id="PRIVATE",
                                total_seconds_left=329,
                                is_active=True,
                            )
                        ]
                    }
                )
            )
        )
        self.assertEqual(res["timers"][0]["seconds_left"], 329)
        self.assertNotIn("PRIVATE", str(res))


class DispatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.records = fixture()
        self.calls = []
        self.services = SimpleNamespace(
            has_service=lambda d, s: True, async_call=AsyncMock(side_effect=self.effect)
        )
        self.house = House(
            SimpleNamespace(services=self.services),
            {"room": "Fixture A", "device_id": "example"},
            lambda: None,
        )
        self.house.points = lambda ids=None: [
            p for p in self.records if ids is None or p.eid in ids
        ]
        self.assist = SimpleNamespace(
            api=None, get=AsyncMock(), context=SimpleNamespace(context="local")
        )

    async def effect(self, dom, srv, args, **opts):
        from dataclasses import replace

        self.calls.append((dom, srv, args))
        for i, p in enumerate(self.records):
            if p.eid in args["entity_id"]:
                self.records[i] = replace(p, state="on" if srv == "turn_on" else "off")

    async def do(self, steps, **args):
        steps = [{"room": "here", **step} for step in steps]
        return await self.house.control(
            {"steps": steps, **args}, self.assist, lambda: None
        )

    async def test_room_guard_ignores_transient_state_never_a_new_identity(self):
        from dataclasses import replace

        self.records = [replace(p, identity=p.eid + "-fixture") for p in self.records]
        req = [dict(kind="light", action="on")]
        result = await self.do(req)
        guard = result["_binding"]
        self.assertEqual(len(guard), 64)
        self.assertEqual((await self.do(req, _expect=guard))["status"], "ok")
        self.calls.clear()
        for mutation in (
            {"identity": "replaced"},
            {"room": "Different"},
            {"name": "Renamed"},
            {"platform": "other"},
            {"exposed": False},
            {"allowed": False},
        ):
            original = self.records[0]
            self.records[0] = replace(original, **mutation)
            with self.assertRaises(Refusal):
                await self.do(req, _expect=guard)
            self.records[0] = original
        with self.assertRaises(Refusal):
            await self.do([dict(kind="light", action="off")], _expect=guard)
        with self.assertRaises(Refusal):
            await self.do([dict(kind="light", action="on", room="all")], _expect=guard)
        self.records.append(replace(device("light", "New"), identity="new"))
        with self.assertRaises(Refusal):
            await self.do(req, _expect=guard)
        self.assertFalse(self.calls)
        self.assertIsNone(self.house.review.get())

    async def test_no_scope_no_effect(self):
        with self.assertRaisesRegex(Refusal, "need_room"):
            await self.house.control(
                {"steps": [dict(kind="light", action="off")]}, self.assist, lambda: None
            )
        self.assertFalse(self.calls)

    async def test_one_write_no_retarget(self):
        steps = [dict(kind="light", action="on")]
        self.assertEqual((await self.do(steps, preview=True))["targets"], 2)
        self.assertEqual(self.calls, [])
        self.assertEqual((await self.do(steps))["status"], "ok")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(
            set(self.calls[0][2]["entity_id"]), {p.eid for p in self.records[:2]}
        )

    async def test_stale_approval(self):
        result = await self.do([dict(kind="light", action="on", room="all")])
        self.assertEqual(result["status"], "approval_required")
        self.assertFalse(self.calls)
        code = self.house.review.get()[0]
        self.records.append(device("light", "New"))
        with patch("fixture_house.home_runtime.Assist", return_value=self.assist):
            with self.assertRaisesRegex(Refusal, "changed"):
                await self.house.decide(code, True, None)
        self.assertIsNone(self.house.review.get())
        self.assertFalse(self.calls)

    async def test_review_accept_or_decline(self):
        for allow in [False, True]:
            await self.do([dict(kind="light", action="on", room="all")])
            code = self.house.review.get()[0]
            with patch("fixture_house.home_runtime.Assist", return_value=self.assist):
                result = await self.house.decide(code, allow, None)
            self.assertEqual(result["status"], "ok" if allow else "declined")
            self.assertIsNone(self.house.review.get())
            self.assertEqual(len(self.calls), int(allow))

    async def test_no_retry_after_native_dispatch(self):
        self.assist.api = True
        self.assist.resolve = lambda c: {"area": "Fixture A"}
        self.assist.invoke = AsyncMock(side_effect=TimeoutError)
        with self.assertLogs("fixture_house.home_runtime", level="WARNING"):
            result = await self.do([dict(kind="light", action="on")])
        self.assertEqual(result["status"], "unconfirmed")
        self.assist.invoke.assert_awaited_once()
        self.services.async_call.assert_not_awaited()

    async def test_turn_latch_and_untrusted_fields(self):
        with patch("fixture_house.home_runtime.Assist", return_value=self.assist):
            turn = HouseholdTurn(self.house, AsyncMock(), None, lambda: None)
        for name, args in (
            ("home_status", dict(topic="light", service="invalid")),
            ("home_history", dict(topic="camera", minutes=21)),
        ):
            self.assertNotEqual((await turn.call(name, args))["status"], "ok")
        self.assertEqual(
            (
                await turn.call(
                    "home_control",
                    {"steps": [dict(kind="light", room="here", action="on")]},
                )
            )["status"],
            "ok",
        )
        for name, args in (
            ("music", dict(action="pause")),
            ("shopping", dict(action="add", item="one")),
            ("timer", dict(action="start", seconds=30)),
        ):
            self.assertEqual((await turn.call(name, args))["status"], "blocked")
        self.assertEqual(len(self.calls), 1)

    async def test_schema_and_multi_call(self):
        handler = Tools(None, None, Turn(1, True, False), True, None, native=True)
        for args in [
            dict(steps=[]),
            dict(steps=[{"kind": "light", "action": "on", "entity_id": "*"}]),
            dict(steps=[dict(kind="light", action="set", value=True)]),
            dict(steps=[dict(kind="light", action="set", value=float("nan"))]),
            dict(steps=[dict(kind="light", action="on")], approve=True),
        ]:
            self.assertEqual(
                (await handler.invoke("home_control", args))["status"], "invalid"
            )
        self.assertEqual(handler.sequence, 0)
        req = [
            dict(call_id=str(i), name=n, arguments=json.dumps(a), status="completed")
            for i, (n, a) in enumerate(
                [
                    ("home_control", dict(steps=[dict(kind="light", action="off")])),
                    ("timer", dict(action="start", seconds=5)),
                    ("music", dict(action="pause")),
                ]
            )
        ]
        out = [
            json.loads(x["output"])
            async for x in tool_outputs({}, req, handler, (), set())
        ]
        self.assertTrue(all(i["status"] == "one_command_at_a_time" for i in out))
        self.assertEqual(handler.sequence, 0)
        self.assertNotIn("Fixture", json.dumps(home_tools.SPECS))
