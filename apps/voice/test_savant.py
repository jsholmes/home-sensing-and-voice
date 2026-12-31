"""Synthetic restricted appliance. No household identifiers, credentials or network."""

import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

pkg = types.ModuleType("appliance_fixture")
pkg.__path__ = [
    str(Path(__file__).parent / "home_assistant/custom_components/jarvis_input")
]
sys.modules[pkg.__name__] = pkg
from appliance_fixture import savant
from appliance_fixture.home_runtime import House
from appliance_fixture.home_model import Refusal, inspect_house


class Appliance(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.house = House(
            None, {"device_id": "mic", "room": "Study", "savant": True}, lambda: None
        )
        self.house.points = lambda: []
        self.ops = []
        self.mode = "heat"
        self.heat = 65.0
        self.pin = "a" * 64
        self.patch = patch.object(savant, "exchange", self.exchange)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    async def exchange(self, house, cmd, check):
        self.ops.append(cmd)
        if cmd == "climate":
            return dict(
                zones=[
                    dict(
                        id="111",
                        room="Study",
                        mode=self.mode,
                        heat=self.heat,
                        cool=75.0,
                        modes=["heat", "cool", "off", "auto"],
                        temp=64,
                    )
                ],
                schedules=[dict(name="Weekday", enabled=True, zones=["111"])],
            )
        if cmd == "scenes":
            return {"scenes": {self.pin: "Night lights"}}
        return {"status": "sent" if cmd.startswith("scene ") else "ok"}

    async def call(self, *steps, preview=False):
        return await self.house.control(
            dict(steps=list(steps), preview=preview), None, lambda: None
        )

    def climate(self, v=67):
        return dict(room="here", kind="climate", action="set", value=v)

    async def test_fresh_temperatures_and_program(self):
        pts = await savant.extra(self.house, "climate", lambda: None)
        data = inspect_house(pts, {"topic": "climate", "room": "here"}, "Study", {})
        self.assertEqual(data["devices"][0]["target"], 65)
        self.assertEqual(data["devices"][0]["programs"][0]["name"], "Weekday")
        self.assertEqual((await self.call(self.climate()))["confirmed"], 1)
        self.assertEqual(self.ops[-1], "change 111 heat 67 heat 65.0 75.0")

    async def test_restrictions(self):
        for s in (
            self.climate(95),
            self.climate(65.5),
            dict(self.climate(), room="Other"),
        ):
            with self.assertRaises(Refusal):
                await self.call(s)
        for mode in ("unavailable", "auto", "off"):
            self.mode = mode
            with self.assertRaises(Refusal):
                await self.call(self.climate())
        self.assertEqual(set(self.ops), {"climate"})

    async def test_approval_and_drift(self):
        for s in (self.climate(72), dict(room="here", kind="climate", action="cool")):
            self.assertEqual((await self.call(s))["status"], "approval_required")
            steps, req = self.house.review.claim(self.house.review.get()[0])
            self.heat += 1
            with self.assertRaises(Refusal):
                await self.house.execute(None, steps, req, lambda: None)
        self.assertEqual(set(self.ops), {"climate"})

    async def test_exact_scene_and_review(self):
        step = dict(kind="scene", room="Savant", name="Night lights", action="activate")
        with self.assertRaises(Refusal):
            await self.call(dict(step, name="lights"))
        with self.assertRaises(Refusal):
            await self.call(step, self.climate())
        self.assertEqual((await self.call(step, preview=True))["status"], "preview")
        self.assertEqual((await self.call(step))["status"], "approval_required")
        self.assertFalse(any(x.startswith("scene ") for x in self.ops))
        steps, req = self.house.review.claim(self.house.review.get()[0])
        self.assertEqual(
            (await self.house.execute(None, steps, req, lambda: None))["status"], "sent"
        )
        self.assertEqual(self.ops[-1], "scene " + self.pin)
