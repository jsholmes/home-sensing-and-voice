"""Paired relative climate proposals are bound to current speech."""

import unittest
from unittest.mock import AsyncMock
import test_viewing as fixture


class ZoneVoice(unittest.IsolatedAsyncioTestCase):
    def tools(self, text):
        t = fixture.Session.tools(self, text, enable=False)
        t.enable_programs(media=True)
        t._exchange = AsyncMock(return_value=dict(status="ok"))
        return t

    async def ask(self, text, action="raise_target", value=2, room="here"):
        t = self.tools(text)
        args = dict(steps=[dict(kind="climate", action=action, value=value, room=room)])
        r = await t.invoke("home_control", args)
        return r, t._exchange

    async def test_explicit_zone_amount_and_sign(self):
        for words, action, value, room in (
            ("Warm this room by two degrees.", "raise_target", 2, "here"),
            ("Please make it three degrees warmer.", "raise_target", 3, "here"),
            ("Cool the office by 2 degrees.", "lower_target", 2, "Office"),
            ("Can you lower the thermostat one degree?", "lower_target", 1, "here"),
            ("Turn the thermostat up by four degrees.", "raise_target", 4, "here"),
            ("Please make the bedroom a degree cooler.", "lower_target", 1, "Bedroom"),
            ("Raise the temperature in here by 2°F.", "raise_target", 2, "here"),
        ):
            r, wire = await self.ask(words, action, value, room)
            self.assertEqual(r["status"], "ok", words)
            self.assertEqual(wire.await_count, 1)

    async def test_explicit_directional_destination_is_an_absolute_request(self):
        for text, target, room in (
            ("Turn this thermostat up to 70.", 70, "here"),
            ("Lower the thermostat to 64.", 64, "here"),
            (
                "Please raise the kitchen temperature to sixty-eight degrees.",
                68,
                "Kitchen",
            ),
            ("Set the temperature down to 61°F.", 61, "here"),
            ("Turn down the heat to 65.", 65, "here"),
        ):
            result, wire = await self.ask(text, "set", target, room)
            self.assertEqual(result["status"], "ok", text)
            self.assertEqual(wire.await_count, 1)
        for words, action, target in (
            ("Turn this thermostat up to 70.", "set", 71),
            ("Lower the thermostat to 64.", "lower_target", 4),
            ("Lower the guest room thermostat to 64.", "set", 64),
            ("Turn this thermostat up to 69 until tomorrow.", "set", 69),
            ("Turn this thermostat up by 1 to 69.", "set", 69),
        ):
            result, wire = await self.ask(words, action, target)
            self.assertNotEqual(result["status"], "ok", words)
            wire.assert_not_awaited()

    async def test_misheard_relative_absolute_or_delayed_requests_never_cross(self):
        for args in (
            ("Don't warm this room by two degrees.",),
            ("Cool this room by two degrees.",),
            ("Warm the kitchen by two degrees.",),
            ("Warm every room by two degrees.", "raise_target", 2, "all"),
            ("Make every room warmer by two degrees.", "raise_target", 2, "all"),
            (
                "Warm the kitchen by two degrees until breakfast.",
                "raise_target",
                2,
                "Kitchen",
            ),
            ("Can you increase the setpoint by two degrees?", "set", 68),
            ("Make it two degrees warmer at midnight.",),
            ("Show me how to raise the temperature by two degrees.",),
            ("Warm every room by two degrees.",),
            ("Warm this room by three degrees.",),
            ("Warm this room by two degrees until breakfast.",),
            ("Warm the spa by two degrees.",),
            ("Warm this room by two degrees.", "set", 70),
            ("Make it two degrees cooler.", "set", 67),
            ("Warm this room by two degrees and turn off the TV.",),
            ("If the heater comes on, warm this room by two degrees.",),
            ("Switch to winter and raise this room two degrees.",),
            ("Warm this room by two degrees Celsius.",),
            ("Turn it up.",),
            ("Why is it cold in here?",),
        ):
            r, wire = await self.ask(*args)
            self.assertNotEqual(r["status"], "ok", args)
            wire.assert_not_awaited()

    async def test_local_heating_question_narrows_omitted_zone(self):
        t = self.tools("Explain why heating this room isn’t working.")
        await t.invoke("home_status", dict(topic="climate"))
        self.assertEqual(
            t._exchange.await_args.args[1], dict(topic="climate", room="here")
        )
        t = self.tools("Which thermostats are offline?")
        await t.invoke("home_status", dict(topic="climate"))
        self.assertEqual(t._exchange.await_args.args[1], dict(topic="climate"))

    async def test_absolute_still_routes_and_ambiguous_text_cannot_change_mode(self):
        self.assertEqual(
            (await self.ask("Set this thermostat to 70.", "set", 70))[0]["status"], "ok"
        )
        t = self.tools("Make it two degrees warmer.")
        await t.invoke(
            "home_control",
            dict(steps=[dict(kind="climate", action="heat", room="here")]),
        )
        t._exchange.assert_not_awaited()
