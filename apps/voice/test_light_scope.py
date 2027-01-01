"""Simulated paired lighting. No physical devices or waiting for a real fade."""

import unittest
from dataclasses import replace
from unittest.mock import AsyncMock
import home_tools as ht
import test_lighting_memory as lit
from test_native_house import device
from fixture_house import home_graph as graph
from fixture_house.home_model import Refusal
from fixture_house import light_memory as memory

FADE = "Fade the room to dark over ten minutes."
EXCEPT = "Turn off every light except the stairs and the nursery."
FADE_ARGS = {"action": "fade_out"}
EXCEPT_ARGS = {"action": "off_except"}


class Parse(unittest.TestCase):
    def test_native_transition_capabilities(self):
        def supported(platform="lutron", **kw):
            attrs = dict(supported_color_modes=["brightness"], supported_features=32)
            attrs.update(kw)
            return graph.as_point(
                eid="light.desk",
                platform=platform,
                room="Study",
                name="Desk",
                friendly="Desk",
                device_class=None,
                state="on",
                attributes=attrs,
                identity="lamp",
                house=True,
            ).attrs.get("native_fade")

        self.assertTrue(supported())
        self.assertFalse(supported("group"))
        self.assertFalse(supported(supported_features=0))
        self.assertFalse(supported(supported_color_modes=["onoff"]))
        self.assertFalse(supported(entity_id=["light.study"]))

    def test_only_spoken_scope_and_duration(self):
        for words, a, b in [
            (FADE, FADE_ARGS, dict(seconds=600)),
            (
                "Hey Jarvis, fade out the lights over a minute and ten seconds please.",
                FADE_ARGS,
                dict(seconds=70),
            ),
            (
                "Fade the lights in here to black over 45 seconds.",
                FADE_ARGS,
                dict(seconds=45),
            ),
            (
                "Turn off all the lights but leave the nursery alone.",
                EXCEPT_ARGS,
                dict(rooms=["nursery"]),
            ),
            (EXCEPT, EXCEPT_ARGS, dict(rooms=["stairs", "nursery"])),
            (
                "Please switch off all the lights except for the upstairs hall, den, and the nursery.",
                EXCEPT_ARGS,
                dict(rooms=["upstairs hall", "den", "nursery"]),
            ),
            (
                "Show me what would happen if you turned off all the lights except the nursery.",
                dict(action="preview_except"),
                dict(rooms=["nursery"]),
            ),
            (
                "Preview turning off all lights except the nursery.",
                dict(action="preview_except"),
                dict(rooms=["nursery"]),
            ),
        ]:
            self.assertEqual(ht.lighting_effect(words, "Study", a), dict(a, **b), words)
            self.assertFalse(ht.lighting_effect(words, "Study", dict(a, **b)))
            self.assertFalse(ht.lighting_effect(words, "Study", dict(a, room="here")))
            self.assertTrue(ht.protects_lighting_request(words, "Study"))

    def test_no_shortening_or_fallback(self):
        for words in [
            "Don't " + FADE,
            "Fade out the light over two minutes.",
            "I turned off every light except the den.",
            "Fade this room over 1 minute.",
            "Fade out the lights over 0 seconds.",
            "Fade the lights to dark over 2 hours.",
            "Fade the room to dark over 10.5 minutes.",
            "Fade out the lights over 5 seconds and pause the TV.",
            "Don't turn off all the lights except the nursery.",
            "Turn off all lights except all rooms.",
            "Switch off every light except the den or the hall.",
            "Turn off every light except the den when the movie ends.",
            "Turn off all the lights except the den, kitchen, lounge, study and hall.",
            "Turn off all the lights but leave the nursery on.",
        ]:
            self.assertTrue(ht.protects_lighting_request(words, "Study"), words)
            for args in [FADE_ARGS, EXCEPT_ARGS]:
                self.assertFalse(ht.lighting_effect(words, "Study", args), words)


class Scoped(unittest.IsolatedAsyncioTestCase):
    # Reuse the paired transport fixtures without pulling in unrelated tests.
    setUpRoom = lit.Lighting.setUpRoom
    receiver = lit.Lighting.receiver
    control = lit.Lighting.control
    turn = lit.Lighting.turn
    use_start = lit.Lighting.use_start
    pause = lit.Lighting.pause
    relative_setup = lit.Lighting.relative_setup
    ready = lit.Lighting.ready
    level = lit.Lighting.level
    point_level = lit.Lighting.point_level
    send = lit.Lighting.send

    def setUp(self):
        lit.Lighting.setUp(self)
        self.policy["house_scope"] = True
        for i, p in enumerate(self.points[:3]):
            self.points[i] = replace(p, attrs=dict(p.attrs, native_fade=True))
        for room in ["Nursery", "Stairs", "Studio"]:
            self.points.append(
                replace(
                    device(
                        "light",
                        "Lamp",
                        room=room,
                        state="on",
                        level=50,
                        dimmable=True,
                        native_fade=True,
                    ),
                    identity=room + "-id",
                )
            )
        self.wires = []

        async def send(domain, service, data, **kw):
            self.wires.append((domain, service, data))
            if self.fault == "lost":
                raise TimeoutError
            if self.fault == "echo":
                return
            for i, p in enumerate(self.points):
                if p.eid in data["entity_id"]:
                    self.points[i] = replace(p, state="off")

        self.hass.services.async_call = AsyncMock(side_effect=send)

    async def ask(
        self, words=EXCEPT, args=EXCEPT_ARGS, tool="room_lighting", enable=True
    ):
        return await lit.Lighting.ask(
            self,
            words,
            args,
            tool,
            (lambda t: t.enable_scoped_lights()) if enable else None,
        )

    async def test_single_native_fade_no_optimistic_completion(self):
        self.points[1] = replace(self.points[1], attrs={"dimmable": False})
        result = await self.ask(FADE, FADE_ARGS)
        self.assertEqual(result["status"], "sent", result)
        self.assertFalse(result["completion_verified"])
        self.assertEqual(result["fixed_lights_unchanged"], 1)
        self.assertEqual(
            self.wires,
            [
                (
                    "light",
                    "turn_off",
                    dict(entity_id=[self.points[0].eid], transition=600),
                )
            ],
        )
        self.assertTrue(all(p.state == "on" for p in self.points[-3:]))
        self.assertIsNone(self.house.review.get())

    async def test_unsupported_fade_never_dispatches_an_instant_off(self):
        self.points[1] = replace(self.points[1], attrs={"dimmable": True})
        self.assertEqual(
            (await self.ask(FADE, FADE_ARGS))["status"], "fade_unsupported"
        )
        self.assertFalse(self.wires)

    async def test_fade_not_repeated_on_error(self):
        self.fault = "lost"
        self.assertEqual((await self.ask(FADE, FADE_ARGS))["status"], "unconfirmed")
        self.assertEqual(len(self.wires), 1)

    async def test_reject_unspoken_duration_and_older_adapter(self):
        for args in [
            dict(FADE_ARGS, seconds=1),
            dict(FADE_ARGS, name="A"),
            EXCEPT_ARGS,
        ]:
            await self.ask(FADE, args)
        await self.ask(FADE, FADE_ARGS, enable=False)
        for n in (True, 0, 2.5, 601, "30"):
            self.assertNotEqual(
                (await self.turn().call("room_lighting", dict(FADE_ARGS, seconds=n)))[
                    "status"
                ],
                "sent",
            )
        self.assertFalse(self.wires)
        self.assertIsNone(self.house.review.get())

    async def test_no_broader_substitute(self):
        for words in [
            EXCEPT,
            FADE,
            "Do not " + EXCEPT,
            "Turn off all the lights but leave the den on.",
        ]:
            for room in ("all", "here"):
                await self.ask(
                    words,
                    dict(steps=[dict(kind="light", room=room, action="off")]),
                    "home_control",
                )
                self.assertFalse(self.wires, words)
                self.assertIsNone(self.house.review.get(), words)

    async def test_preview_has_no_approval_or_dispatch(self):
        result = await self.ask(
            "Preview switching off all lights except the nursery.",
            dict(action="preview_except"),
        )
        self.assertEqual(result["status"], "preview", result)
        self.assertEqual(result["preserved"], ["Nursery"])
        self.assertTrue(result["would_need_approval"])
        self.assertFalse(self.wires)
        self.assertIsNone(self.house.review.get())

    async def test_admin_approves_exact_pinned_roster_once(self):
        result = await self.ask()
        self.assertEqual(result["status"], "approval_required", result)
        self.assertFalse(self.wires)
        code, _, steps, req = self.house.review.get()
        self.assertIsInstance(req, memory.LightRequest)
        self.assertIn("Leave Nursery, Stairs untouched", steps[0].describe())
        self.assertFalse(self.house.compile(steps)[0].intent)
        with self.assertRaises(Refusal):
            await self.house.decide("wrong", True, None)
        self.assertFalse(self.wires)
        result = await self.house.decide(code, True, None)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(
            self.wires,
            [
                (
                    "light",
                    "turn_off",
                    dict(
                        entity_id=sorted(
                            [p.eid for p in self.points[:3]] + [self.points[-1].eid]
                        )
                    ),
                )
            ],
        )
        for p in self.points[-3:-1]:
            self.assertEqual(p.state, "on")
        with self.assertRaises(Refusal):
            await self.house.decide(code, True, None)
        self.assertEqual(len(self.wires), 1)

    async def test_declined_or_expired_never_dispatches(self):
        await self.ask()
        code = self.house.review.get()[0]
        result = await self.house.decide(code, False, None)
        self.assertEqual(result["status"], "declined")
        await self.ask()
        code, expiry, *_ = self.house.review.get()
        self.assertIsNone(self.house.review.get(expiry))
        with self.assertRaises(Refusal):
            await self.house.decide(code, True, None)
        self.assertFalse(self.wires)

    async def test_roster_or_exception_changed_blocks_approval(self):
        for i in (0, -2, -1):
            await self.ask()
            code = self.house.review.get()[0]
            prior = self.points[i]
            self.points[i] = replace(prior, identity=prior.identity + "-new")
            with self.assertRaises(Refusal):
                await self.house.decide(code, True, None)
            self.points[i] = prior
        await self.ask()
        code = self.house.review.get()[0]
        self.policy["house_scope"] = False
        with self.assertRaises(Refusal):
            await self.house.decide(code, True, None)
        self.assertFalse(self.wires)

    async def test_unknown_or_ambiguous_exception_does_not_propose(self):
        self.points.pop(-2)
        result = await self.ask()
        self.assertEqual(result["status"], "unknown_room", result)
        self.assertIsNone(self.house.review.get())
        self.assertEqual(result["exception"], "stairs")
        self.points.extend(
            [
                replace(
                    self.points[0],
                    eid="light.stairs" + str(i),
                    identity="steps" + str(i),
                    room=r,
                )
                for i, r in enumerate(["Stairs", "The Stairs"])
            ]
        )
        self.assertEqual((await self.ask())["status"], "ambiguous_room")
        self.assertIsNone(self.house.review.get())
        self.assertFalse(self.wires)

    async def test_scope_must_be_complete_individual_and_authorized(self):
        original = self.points[0]
        for change in (
            dict(allowed=False),
            dict(room=""),
            dict(identity=""),
            dict(platform="group"),
            dict(attrs={"grouped_light": True}),
            dict(state="unavailable"),
        ):
            self.points[0] = replace(original, **change)
            await self.ask()
            self.assertFalse(self.wires)
            self.assertIsNone(self.house.review.get())

    async def test_large_fade_and_busy_lamp_are_blocked(self):
        with self.house.reserve([self.points[0].eid]):
            result = await self.ask(FADE, FADE_ARGS)
            self.assertEqual(result["status"], "busy")
        for i in range(24):
            self.points.append(
                replace(self.points[0], eid=f"light.other{i}", identity=f"other{i}")
            )
        result = await self.ask(FADE, FADE_ARGS)
        self.assertEqual(result["status"], "scope")
        self.assertFalse(self.wires)

    async def test_admin_approval_cannot_cross_into_plain_control(self):
        for request in [
            dict(kind="light", action="fade_out", room="here", value=20),
            dict(kind="light", action="off", room="all", rooms=["Den"]),
            dict(kind="light", action="off_except", room="all"),
        ]:
            output = await self.turn().call("home_control", dict(steps=[request]))
            self.assertNotIn(output["status"], ("ok", "sent", "approval_required"))
        self.assertFalse(self.wires)
        self.assertIsNone(self.house.review.get())

    async def test_no_permission_or_mismatched_origin(self):
        self.policy["house_scope"] = False
        await self.ask()
        self.policy["house_scope"] = True
        self.origin = ("other", *self.origin[1:])
        for words, args in [(EXCEPT, EXCEPT_ARGS), (FADE, FADE_ARGS)]:
            await self.ask(words, args)
        self.assertFalse(self.wires)
        self.assertIsNone(self.house.review.get())

    async def test_dispatch_without_readback_stays_unconfirmed(self):
        self.fault = "echo"
        await self.ask()
        result = await self.house.decide(self.house.review.get()[0], True, None)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["confirmed"], 1)
        self.assertEqual(len(self.wires), 1)
