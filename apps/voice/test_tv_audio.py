"""Synthetic receiver, television and room. No appliance, credentials or HTTP."""

import json
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from test_native_house import House, HouseholdTurn, device, Refusal
from fixture_house import tv_audio as audio
from fixture_house.voice_area import related_labels
from home_tools import writes
from turn_assessment import evidence
from review_turns import call_summary

ROOM = "West Bedroom"
DEVICE = "fictional-flat-panel"
SPEAKER = "assist_satellite.desk"
CONFIG = audio.Route(ROOM, "10.55.44.33", "001122334455", DEVICE, 62, 65)
IDENTITY = b"<Device><ModelName>CINEMA 40</ModelName><MacAddress>001122334455</MacAddress></Device>"
PEER = "media_player.study"
REMOTE = "remote.study"


def state(
    tick,
    *,
    power="ON",
    mute="off",
    source="BD",
    rename="Apple TV",
    mode="variable",
    limit="OFF",
):
    return f"""<rx><cmd><zone1>{power}</zone1><zone2>OFF</zone2></cmd>
    <cmd><zone1><source>{source}</source></zone1></cmd>
    <cmd><zone1><volume>{tick / 2 - 80:.1f}</volume><state>{mode}</state>
    <limit>{limit}</limit><disptype>ABSOLUTE</disptype><dispvalue> {tick / 2:.1f}</dispvalue>
    </zone1><zone2><volume>-40</volume></zone2></cmd>
    <cmd><zone1>{mute}</zone1></cmd>
    <cmd><functionrename><list><name>Media Player</name><rename>Sonos </rename></list>
    <list><name>Blu-ray</name><rename>{rename}   </rename></list></functionrename></cmd></rx>""".encode()


class Audio(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.policy = dict(
            room=ROOM,
            device_id="pe",
            satellite_id=SPEAKER,
            playback=True,
            follow_device_area=True,
            apple_tvs={ROOM: DEVICE},
            tv_audio=CONFIG,
            lights=True,
        )
        self.player = NS(state="paused", attributes={"app_name": "A show"})
        self.hass = NS(
            states={PEER: self.player, REMOTE: NS(state="on", attributes={})},
            services=NS(has_service=lambda *a: True, async_call=AsyncMock()),
        )
        self.house = House(self.hass, self.policy, lambda: None)
        self.sonos = device(
            "media_player",
            "Music",
            ROOM,
            kind="speaker",
            state="idle",
            platform="sonos",
            volume=27,
            grouped=False,
        )
        self.house.points = lambda only=None: [self.sonos]
        self.enterContext(
            patch("fixture_house.television.entities", return_value=(PEER, REMOTE))
        )
        self.enterContext(
            patch(
                "fixture_house.home_runtime.Assist",
                return_value=NS(context=NS(context=None), api=None),
            )
        )
        self.enterContext(patch.object(audio, "http", self.fake))
        self.reads = 0
        self.sent = []
        self.ticks = 98
        self.metadata = {}
        self.identity = IDENTITY
        self.callback = lambda: None
        self.wire_timeout = False
        self.hold = False
        self.bad = False

    async def fake(self, route, path, data=None):
        self.assertEqual(route, CONFIG)
        if path == audio.DEVICE:
            return self.identity
        if path == audio.STATUS:
            self.reads += 1
            self.assertEqual(data, audio.REQUEST)
            self.callback()
            return state(self.ticks, **self.metadata)
        self.assertRegex(path, r"^/goform/formiPhoneAppVolume\.xml\?1\+-[0-9]+\.[05]$")
        self.assertIsNone(data)
        self.sent.append(path)
        if self.wire_timeout:
            raise TimeoutError
        if not self.hold:
            self.ticks = int(2 * (float(path.split("+")[-1]) + 80)) + int(self.bad)
        return b"OK"

    def fresh(self):
        t = HouseholdTurn(self.house, NS(suppress_listening=False), None, lambda: None)
        t.origin = ("pe", SPEAKER, ROOM)
        return t

    async def run_request(self, action, **kwargs):
        return await self.fresh().call("tv_volume", {"action": action, **kwargs})

    def test_scale_round_trip_and_settings(self):
        for n in range(101):
            self.assertEqual(audio.State(audio.ticks(n), False).level, n)
        self.assertEqual(audio.ticks(50), 98)
        self.assertEqual(audio.ticks(62), 122)
        self.assertTrue(writes("tv_volume", {"action": "movie"}))
        self.assertFalse(writes("tv_volume", {"action": "status"}))
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            p = folder / "tv_audio.json"
            self.assertIsNone(audio.load(folder, self.policy))
            p.write_text(json.dumps(asdict(CONFIG)))
            p.chmod(0o600)
            self.assertEqual(audio.load(folder, self.policy), CONFIG)
            for overrides in (
                dict(host="example.test"),
                dict(host="198.51.100.3"),
                dict(mac="any"),
                dict(ceiling=96),
                dict(movie=66),
                dict(device="other"),
                dict(room="East"),
                dict(path="/change"),
            ):
                with self.subTest(overrides=overrides):
                    p.write_text(json.dumps(asdict(CONFIG) | overrides))
                    with self.assertRaises((ValueError, TypeError)):
                        audio.load(folder, self.policy)

    async def test_relative_change_and_one_write(self):
        self.ticks = audio.ticks(63)
        t = self.fresh()
        snap = await t.call("tv_volume", {"action": "status"})
        self.assertEqual(snap["level"], 63)
        self.assertFalse(t.used)
        out = await t.call("tv_volume", {"action": "down", "room": "here", "value": 3})
        self.assertEqual(
            (out["before"], out["level"], out["confirmed"]), (63, 60, True)
        )
        self.assertEqual(self.sent, ["/goform/formiPhoneAppVolume.xml?1+-21.0"])
        self.assertNotIn("10.55.", json.dumps(out))
        self.hass.services.async_call.assert_not_awaited()
        self.assertEqual(
            (await t.call("tv_volume", {"action": "up"}))["status"], "blocked"
        )
        self.assertEqual(
            (await t.call("television", {"action": "resume"}))["status"], "blocked"
        )
        self.assertFalse(self.house.busy)

    async def test_receiver_lesson_binds_direction_not_last_value(self):
        from room_skills import Learning, verified
        from live_tools import public_result
        from test_room_skills import record

        book = Learning(
            Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        )
        phrase = "turn the tv volume down by three notches"
        args = {"action": "down", "room": "here", "value": 3}
        result = await self.fresh().call("tv_volume", args)
        self.assertNotIn("_binding", public_result(result))
        data = record(text=phrase)
        data["voice_area"] = ROOM
        call = data["calls"][0]
        call.update(name="tv_volume", arguments=args, result=result)
        book.observe(data)
        skill = book.match(ROOM, phrase)
        self.assertIsNotNone(skill)
        self.assertEqual(skill, book.match(ROOM, "turn down the tv volume by 3 points"))
        self.assertIsNone(book.match(ROOM, "turn the volume down by 3"))
        self.assertIsNone(book.match(ROOM, "turn the tv volume up by 3"))
        self.assertIsNone(book.match(ROOM, "turn the tv volume down by 5"))
        self.assertTrue(skill.plan.matches(skill.plan.phrase().lower()))
        self.assertEqual(len(book.report()["skills"]), 1)
        self.assertIsNone(
            verified(dict(call, result={**result, "confirmed": False}), ROOM)
        )
        self.assertIsNone(verified(dict(call, result={**result, "level": 53}), ROOM))
        self.sent.clear()
        name, replay = skill.plan.operation()
        self.ticks = audio.ticks(62)
        for changed in (dict(replay, value=8), dict(replay, action="up")):
            out = await self.fresh().call(name, dict(changed, _expect=skill.stamp))
            self.assertEqual(out["status"], "changed")
            self.assertFalse(self.sent)
        out = await self.fresh().call(name, dict(replay, _expect=skill.stamp))
        self.assertEqual(out["level"], 59)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(
            verified(dict(call, arguments=replay, result=out), ROOM), skill
        )

    async def test_direction_survives_model_set_proposal(self):
        from live_tools import Tools
        from live import Turn

        t = Turn(1, True, False)
        t.paired.set()
        for phrase, action, expected in [
            ("Would you lower it to 57?", "set", "lower_to"),
            ("Turn the volume up to 57.", "set", "raise_to"),
            ("Set the volume to 57.", "set", "set"),
            ("Down three notches", "set", None),
            ("Turn up the TV.", "down", None),
            ("It's too loud. Bring it down to 57.", "raise_to", None),
            ("Turn it down, no, turn it up.", "up", None),
            ("Turn the lights up and lower the movie volume to 42.", "set", "lower_to"),
            ("Turn the TV down and turn the lights up.", "down", "down"),
            ("Raise the blinds and turn the TV down by two.", "set", None),
            ("Turn the lights down and set the TV to 60.", "set", "set"),
            ("Set the volume to 52 while raising the blinds.", "set", "set"),
            ("Lower the lights, turn up the volume.", "down", None),
            ("Turn the volume down and up.", "up", None),
            ("Lower the blinds and turn it up.", "up", None),
            ("Volume up, no, turn it down and lower the shades.", "down", None),
            ("Turn the volume and the lights down.", "up", None),
            ("Turn the TV up, then turn it down with the lights.", "up", None),
            ("Lower the blinds. Turn up the volume.", "up", "up"),
            ("Lower the lights, then raise the TV by two.", "up", "up"),
            ("Turn up the TV two clicks and lower the lights.", "set", None),
            ("Turn up the movie by two and switch the lights off.", "up", "up"),
            ("Turn down the lights and TV volume.", "up", None),
            ("Turn down the lights and TV volume.", "set", "lower_to"),
            ("Raise the blinds and the TV sound.", "down", None),
            ("Turn up the lights, fan and TV volume.", "down", None),
            ("Turn the TV volume down and the lights.", "up", None),
            ("Turn the lights up and turn the TV volume down.", "down", "down"),
            ("Turn the lights up and the TV volume down.", "up", None),
            ("Lower the lights and the TV set.", "up", None),
            (
                "Hey Jarvis, please raise the blinds and lower TV volume.",
                "down",
                "down",
            ),
            ("Turn it down.", "status", "status"),
        ]:
            with self.subTest(phrase=phrase):
                tools = Tools(None, None, t, True, None, native=True, area=ROOM)
                tools.enable_tv_volume()
                t.trace = NS(
                    data={
                        "user": {
                            "text": phrase,
                            "state": "complete",
                            "source": "realtime",
                        }
                    }
                )
                tools._exchange = AsyncMock(return_value={"status": "ok"})
                r = await tools.invoke(
                    "tv_volume",
                    dict(
                        action=action,
                        **(
                            {"value": 57 if action == "set" else 2}
                            if action != "status"
                            else {}
                        ),
                    ),
                )
                if expected is None:
                    self.assertEqual(r["status"], "direction_conflict")
                    tools._exchange.assert_not_awaited()
                    self.assertTrue(tools.used)
                else:
                    self.assertEqual(
                        tools._exchange.await_args.args[1]["action"], expected
                    )

    async def test_direction_never_reversed(self):
        for act, value in [("lower_to", 57), ("raise_to", 44)]:
            result = await self.run_request(act, value=value)
            self.assertEqual(
                (result["status"], result["level"]), ("direction_conflict", 50)
            )
        self.assertFalse(self.sent)
        self.ticks = audio.ticks(63)
        self.assertEqual((await self.run_request("lower_to", value=57))["level"], 57)
        self.assertEqual(self.sent, ["/goform/formiPhoneAppVolume.xml?1+-24.0"])

    async def test_movie_only_on_request_and_bounded(self):
        self.assertEqual((await self.run_request("status"))["level"], 50)
        self.assertFalse(self.sent)
        self.assertEqual((await self.run_request("movie"))["level"], 62)
        self.assertTrue((await self.run_request("set", value=62))["already"])
        self.assertEqual(
            (await self.run_request("up", value=4))["status"], "volume_limit"
        )
        self.assertEqual(
            (await self.run_request("set", value=90))["status"], "volume_limit"
        )
        self.assertEqual(self.sent, ["/goform/formiPhoneAppVolume.xml?1+-19.0"])
        self.assertEqual((await self.run_request("up"))["level"], 64)
        self.assertEqual((await self.run_request("down"))["level"], 62)

    async def test_no_redirect_on_inactive_source_or_volume_scheme(self):
        for fields in [
            dict(source="MPLAY"),
            dict(rename="Disc"),
            dict(power="OFF"),
            dict(mute="on"),
            dict(limit="-15.0"),
            dict(mode="fixed"),
            dict(
                rename="Apple TV</rename></list><list><name>DVD</name><rename>Apple TV"
            ),
        ]:
            with self.subTest(fields=fields):
                self.metadata = fields
                result = await self.run_request("down")
                self.assertNotEqual(result["status"], "ok")
        self.metadata = {}
        self.identity = IDENTITY.replace(b"4455", b"4456")
        self.assertEqual((await self.run_request("up"))["status"], "changed")
        self.assertFalse(self.sent)
        self.hass.services.async_call.assert_not_awaited()

    async def test_no_write_on_source_or_control_surprise(self):
        for which in ("source", "level", "player", "mute"):
            self.ticks = 98
            self.reads = 0
            self.metadata = {}
            self.player.state = "playing"

            def change():
                if self.reads == 2:
                    if which == "source":
                        self.metadata["source"] = "MPLAY"
                    if which == "level":
                        self.ticks = 92
                    if which == "player":
                        self.player.state = "unavailable"
                    if which == "mute":
                        self.metadata["mute"] = "on"

            self.callback = change
            self.assertNotEqual((await self.run_request("up"))["status"], "ok")
        self.assertFalse(self.sent)
        self.assertFalse(self.house.busy)

    async def test_busy_and_identity(self):
        for key in (PEER, REMOTE, "receiver:" + CONFIG.mac):
            with self.house.reserve((key,)):
                self.assertEqual((await self.run_request("movie"))["status"], "busy")
        self.assertEqual(
            (await self.run_request("movie", room="East Bedroom"))["status"],
            "wrong_room",
        )
        t = self.fresh()
        t.origin = ("unknown", SPEAKER, ROOM)
        self.assertEqual(
            (await t.call("tv_volume", {"action": "movie"}))["status"], "blocked"
        )
        for k, v in (
            ("playback", False),
            ("tv_audio", None),
            ("apple_tvs", {}),
            ("follow_device_area", False),
        ):
            with patch.dict(self.policy, {k: v}):
                self.assertNotEqual((await self.run_request("down"))["status"], "ok")
        self.assertFalse(self.sent or self.reads)

    async def test_unconfirmed_does_not_repeat(self):
        for reason in ("wire_timeout", "bad", "hold"):
            self.sent.clear()
            self.ticks = 98
            with patch.object(self, reason, True):
                t = self.fresh()
                self.assertEqual(
                    (await t.call("tv_volume", {"action": "down"}))["status"],
                    "unconfirmed",
                )
                self.assertEqual(
                    (await t.call("tv_volume", {"action": "down"}))["status"], "blocked"
                )
                self.assertEqual(len(self.sent), 1)
                self.assertFalse(self.house.busy)

    async def test_no_setting_the_wrong_device(self):
        for v in (24, 57):
            req = {
                "steps": [
                    {"room": "here", "kind": "speaker", "action": "volume", "value": v}
                ]
            }
            self.assertEqual(
                (await self.fresh().call("home_control", req))["status"],
                "inactive_sonos",
            )
        self.assertFalse(self.house.review.pending or self.sent)
        self.hass.services.async_call.assert_not_awaited()
        # A real music stream still uses the original approval threshold.
        self.sonos = replace(self.sonos, state="playing")
        self.assertEqual(
            (await self.fresh().call("home_control", req))["status"],
            "approval_required",
        )

    async def test_bad_args_and_xml(self):
        for action, other in (
            ("mute", {}),
            ("set", {}),
            ("down", {"value": 0}),
            ("up", {"value": 11}),
            ("up", {"value": True}),
            ("set", {"value": 1.1}),
            ("movie", {"value": 80}),
            ("set", {"host": "another", "value": 10}),
            ("down", {"room": "all"}),
            ("set", {"value": -2}),
        ):
            self.assertNotEqual(
                (await self.run_request(action, **other))["status"], "ok"
            )
        self.assertFalse(self.sent)
        for payload in (
            b"",
            b"a" * 160001,
            state(98).replace(b"49.0", b"47.5"),
            state(98).replace(b"<zone1>ON", b"<zone1>ON</zone1><zone1>ON"),
            b"<!DOCTYPE test><rx/>",
        ):
            with self.assertRaises(Refusal):
                audio.parse_state(payload)

    def test_suite_names_are_specific(self):
        self.assertEqual(
            related_labels(
                ROOM,
                [
                    ROOM,
                    "West Bathroom",
                    "Guest West Bathroom",
                    "Guest West Bed",
                    "East Bedroom",
                    "West Hallway",
                    "West Office",
                    "West ignored\nBathroom",
                    "West Guest Bedroom",
                    "West Bathroom",
                ],
            ),
            ["West Bathroom", "West Hallway"],
        )
        self.assertEqual(related_labels("Studio", ["Studio Hallway"]), [])

    async def test_review_distinguishes_receiver_and_inactive_sonos(self):
        x = dict(
            layer="adapter",
            name="tv_volume",
            state="returned",
            arguments={"action": "down", "value": 3},
            result=await self.run_request("down", value=3),
        )
        y = dict(
            layer="adapter",
            name="home_status",
            state="returned",
            arguments={"topic": "speaker"},
            result={
                "status": "ok",
                "devices": [{"state": "idle", "name": "Private", "volume": 27}],
            },
        )
        z = dict(
            layer="adapter",
            name="home_control",
            state="returned",
            arguments={},
            result={"status": "inactive_sonos"},
        )
        self.assertEqual(call_summary(z)["status"], "inactive_sonos")
        report = evidence(
            {
                "user": {"text": "A little quieter"},
                "assistant": [],
                "calls": [x, y, z],
                "outcome": "answer_written",
            }
        )
        self.assertEqual(report["calls"][0]["level"], 47)
        self.assertTrue(report["calls"][0]["confirmed"])
        self.assertEqual(report["calls"][1]["speaker_state"], "idle")
        self.assertNotIn("Private", json.dumps(report))
