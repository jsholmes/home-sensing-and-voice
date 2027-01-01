"""End-to-end receiver tests through the paired wire. Only fictional devices."""

import asyncio
import json
import unittest
from dataclasses import replace

import test_viewing as av
from test_tv_audio import state
from live_session import tool_outputs
from test_combined import proposal
import home_tools as ht

GAME = "Turn down game audio by two clicks."
DOWN = {"action": "down", "value": 2}
MUTE = {"action": "mute"}
QUIET = "Mute the receiver while keeping playback running."
ON = "/goform/formiPhoneAppMute.xml?1+MuteOn"
OFF = "/goform/formiPhoneAppMute.xml?1+MuteOff"


class Receiver(unittest.IsolatedAsyncioTestCase):
    pause = av.Session.pause
    turn = av.Session.turn

    def setUp(self):
        av.Session.setUp(self)
        self.policy["viewing"] = replace(av.PROFILE, startup=True)
        self.state_for("xbox")
        self.muted = False
        self.level = av.tv_audio.ticks(50)
        self.writes = []
        self.reads = 0
        self.fault = None

    def state_for(self, src):
        self.status = dict(av.ACTIVE, source=src)
        self.source = av.INPUTS[src][0]
        self.remote.state = "on" if src == "apple_tv" else "off"
        self.player.state = "playing" if src == "apple_tv" else "off"

    async def receiver(self, route, path, data=None):
        self.assertEqual(route, av.CONFIG)
        au = av.tv_audio
        if path == au.DEVICE:
            return self.identity
        if path == au.STATUS:
            self.assertEqual(data, au.REQUEST)
            self.reads += 1
            if self.reads == 2:
                if self.fault == "manual":
                    self.level -= 4
                if self.fault == "route":
                    self.source = "G2"
                if self.fault == "new_origin":
                    self.side.origin = ("elsewhere", av.SPEAKER, av.ROOM)
            extra = "".join(
                f"<list><name>{v[1]}</name><rename>{v[2]}</rename></list>"
                for v in (av.INPUTS["ps5"], av.INPUTS["xbox"])
            )
            if self.fault == "bad_label":
                extra = extra.replace("Box A", "Unknown")
            if self.fault == "duplicate":
                extra += extra
            return state(
                self.level,
                mute="on" if self.muted else "off",
                source=self.source,
                power="OFF" if self.fault == "off" else "ON",
            ).replace(b"</functionrename>", extra.encode() + b"</functionrename>")
        self.writes.append(path)
        if self.fault == "lost":
            raise TimeoutError
        if self.fault == "ignored":
            return b"ok"
        if path == ON:
            self.muted = True
        elif path == OFF:
            self.muted = False
        elif path.startswith("/goform/formiPhoneAppVolume.xml?1+"):
            self.level = round((float(path.split("+")[1]) + 80) * 2)
        else:
            self.fail("Not an approved path")
        if self.fault == "drift":
            self.level += 4
        if self.fault == "after_source":
            self.source = "BD"
        if self.fault == "after_service":
            self.status["source"] = "apple_tv"
        return b"ok"

    async def control(self, house, cmd, check):
        self.assertEqual(cmd, "view-status")
        return await av.Session.control(self, house, cmd, check)

    async def ask(
        self, words=GAME, args=DOWN, enabled=True, custom=None, name="tv_volume"
    ):
        tools = av.Session.tools(self, words, enable=False)
        tools.enable_viewing(startup=True)
        tools.enable_tv_volume()
        tools.combined = True
        tools.enable_programs(media=True)
        if enabled:
            tools.enable_receiver()
        if custom:
            custom(tools)
        self.tools = tools
        self.side = self.turn()
        ch = av.link.Channel()
        ch.reader, ch.writer = self.outgoing.reader, self.incoming
        server = asyncio.create_task(ch.serve("synthetic", self.side.call))
        try:
            results = [
                json.loads(m["output"])
                async for m in tool_outputs(
                    {}, [proposal(name, args, "sound")], tools, [], set()
                )
            ]
            self.assertEqual(len(results), 1)
            self.assertNotIn(av.CONFIG.mac, str(results))
            self.assertNotIn(av.CONFIG.host, str(results))
            self.assertTrue(all(x == "view-status" for x in self.log))
            self.hass.services.async_call.assert_not_awaited()
            return results[0]
        finally:
            self.outgoing.close()
            await asyncio.wait_for(server, 1)

    async def test_game_audio_does_not_need_an_awake_player(self):
        out = await self.ask()
        self.assertTrue(out.get("confirmed"), out)
        self.assertEqual((out["level"], out["source"]), (48, "xbox"))
        self.assertEqual(len(self.writes), 1)
        self.assertEqual(self.player.state, "off")
        self.assertEqual(self.remote.state, "off")
        self.assertEqual(
            (await self.side.call("tv_volume", dict(MUTE, source="game")))["status"],
            "blocked",
        )

    async def test_mute_and_unmute_the_active_source_only(self):
        self.state_for("apple_tv")
        self.assertTrue((await self.ask(QUIET, MUTE))["muted"])
        self.assertTrue((await self.ask("Mute the TV", MUTE))["already"])
        self.assertFalse(
            (await self.ask("Unmute the movie", dict(action="unmute")))["muted"]
        )
        self.assertEqual(self.writes, [ON, OFF])
        self.assertEqual(self.player.state, "playing")
        self.assertEqual(self.level, av.tv_audio.ticks(50))

    async def test_wrong_source_room_negation_and_unknown_volume(self):
        for words, req in [
            ("Turn down PS5 volume by two clicks", DOWN),
            ("Turn the Xbox up two clicks", DOWN),
            ("Turn the Xbox down by ten clicks", DOWN),
            ("Do not mute the game", MUTE),
            ("Mute and raise the game volume", MUTE),
            ("Mute the game in the office", MUTE),
            ("Mute the microphone", MUTE),
            ("Raise the Xbox to 40", dict(action="up", value=2)),
            ("Mute the TV", dict(action="set", value=0)),
            ("Mute the movie", MUTE),
            (GAME, dict(DOWN, room="Bedroom Two")),
        ]:
            with self.subTest(words=words):
                self.assertNotEqual((await self.ask(words, req))["status"], "ok")
                self.assertFalse(self.writes)
        self.state_for("apple_tv")
        self.assertNotEqual((await self.ask())["status"], "ok")
        self.assertFalse(self.writes)

    async def test_muted_receiver_cannot_be_raised_or_unmuted_above_limit(self):
        self.muted = True
        self.level = av.tv_audio.ticks(66)
        for w, r in [
            ("Turn up game audio", dict(action="up")),
            ("Unmute the receiver", dict(action="unmute")),
        ]:
            self.assertNotEqual((await self.ask(w, r))["status"], "ok")
            self.assertFalse(self.writes)
        self.muted = False
        self.assertTrue((await self.ask(QUIET, MUTE))["confirmed"])
        self.assertEqual(self.writes, [ON])

    async def test_recheck_and_observe_without_retries(self):
        for problem in (
            "manual",
            "route",
            "new_origin",
            "bad_label",
            "duplicate",
            "off",
            "lost",
            "ignored",
            "after_source",
            "after_service",
            "drift",
        ):
            self.state_for("xbox")
            self.reads = 0
            self.writes.clear()
            self.muted = False
            self.fault = problem
            result = await self.ask(QUIET, MUTE)
            with self.subTest(problem=problem):
                if problem in (
                    "lost",
                    "ignored",
                    "after_source",
                    "after_service",
                    "drift",
                ):
                    self.assertEqual(self.writes, [ON])
                    self.assertEqual(result["status"], "unconfirmed")
                else:
                    self.assertFalse(self.writes)
                self.assertFalse(result.get("confirmed"))
                self.assertFalse(self.house.busy)

    async def test_new_path_requires_the_two_peers_and_complete_speech(self):
        for enabled, custom in [
            (False, None),
            (True, lambda t: t.turn.trace.data["user"].update(state="incomplete")),
            (True, lambda t: setattr(t, "looked_on_web", True)),
        ]:
            result = await self.ask(QUIET, MUTE, enabled, custom)
            self.assertNotEqual(result["status"], "ok")
            self.assertFalse(self.writes)
        self.assertNotIn(
            "mute", ht.TV_VOLUME["parameters"]["properties"]["action"]["enum"]
        )

    async def test_do_not_turn_a_receiver_question_into_a_write(self):
        self.state_for("apple_tv")
        denied = await self.ask("What’s the TV volume?", dict(action="up"))
        self.assertEqual(denied["status"], "need_explicit_request")
        self.assertFalse(self.writes)
        checked = await self.ask("What’s the TV volume?", dict(action="status"))
        self.assertEqual(checked["level"], 50)
        self.assertFalse(self.writes)
        self.assertFalse(self.side.used)

    async def test_support_game_sources_by_name_and_guard_direction(self):
        self.state_for("ps5")
        self.status = dict(
            status="busy",
            observed_source="ps5",
            service_off=False,
            projector_off=False,
            stow_signals=False,
        )
        verified = await self.ask("Turn down the PlayStation 5", DOWN)
        self.assertEqual(verified["level"], 48)
        verified = await self.ask(
            "Please set the game volume to 43", dict(action="set", value=43)
        )
        self.assertEqual(verified["level"], 43)
        blocked = await self.ask("Raise the PS5 to 40", dict(action="set", value=40))
        self.assertEqual(blocked["status"], "direction_conflict")
        self.assertEqual(len(self.writes), 2)

    async def test_no_speaker_or_transport_fallback_for_mute(self):
        for tool, cmd in [
            (
                "home_control",
                dict(steps=[dict(kind="speaker", room="here", action="mute")]),
            ),
            ("television", dict(action="pause")),
        ]:
            result = await self.ask(QUIET, cmd, name=tool)
            self.assertEqual(result["status"], "need_explicit_request")
            self.assertFalse(self.writes)

    async def test_active_source_and_level_checks_cannot_be_bypassed(self):
        for args in [
            dict(action="up", room="here", source="apple_tv", value=3),
            dict(action="down", room="here", source="current", value=2),
            dict(action="movie", room="here", source="ps5"),
            dict(action="mute", room="here", source="xbox", value=1),
            dict(action="up", room="here", source="game", value=True),
            dict(action="up", room="here", source="game", value=11),
            dict(action="set", room="here", source="game", value=66),
            dict(action="unmute", room="here", source="unbound"),
            dict(action="set", room="here", source="xbox", value=45, path="/blocked"),
            dict(action="mute", room="other", source="current"),
        ]:
            self.assertNotEqual(
                (await self.turn().call("tv_volume", args))["status"], "ok", args
            )
            self.assertFalse(self.writes)
        self.policy["playback"] = False
        self.assertNotEqual((await self.ask())["status"], "ok")
        self.assertFalse(self.writes)

    async def test_abstain_on_missing_ownership_or_wrong_identity(self):
        for reply in [
            av.OFF,
            dict(av.ACTIVE, source="xbox", projector_off=True),
            dict(av.ACTIVE, source="xbox", status="busy"),
            dict(av.ACTIVE, source="xbox", observed_source="xbox"),
        ]:
            self.status = reply
            self.assertNotEqual((await self.ask())["status"], "ok", reply)
        self.state_for("xbox")
        self.identity = av.IDENTITY.replace(av.CONFIG.mac.encode(), b"ffeeddccbbaa")
        self.assertNotEqual((await self.ask())["status"], "ok")
        self.assertFalse(self.writes)

    def test_speech_and_room_scope(self):
        for words, target in [
            (
                "Turn the Xbox down three notches",
                dict(action="down", value=3, source="xbox"),
            ),
            (
                "Turn the volume down on the PlayStation",
                dict(action="down", value=2, source="ps5"),
            ),
            ("Set the PS5 volume to 52", dict(action="set", value=52, source="ps5")),
            ("Turn up PS 5", dict(action="up", value=2, source="ps5")),
            (
                "Turn up the audio for the game.",
                dict(action="up", value=2, source="game"),
            ),
            (
                "Please make the Xbox a little quieter.",
                dict(action="down", value=2, source="xbox"),
            ),
            (
                "Can you turn down the game a bit?",
                dict(action="down", value=2, source="game"),
            ),
            ("Turn the game audio up a bit", dict(action="up", value=2, source="game")),
            ("Mute the TV in the West Bedroom", dict(action="mute", source="current")),
            ("Mute the Apple TV", dict(action="mute", source="apple_tv")),
            ("Unmute the game", dict(action="unmute", source="game")),
            (
                "Can you mute the receiver without pausing?",
                dict(action="mute", source="current"),
            ),
            ("Should I unmute the receiver?", None),
            ("Mute only the rear speakers", None),
            ("Mute my Sonos", None),
            ("Turn the game down 25 points", None),
            ("Turn off Xbox audio for five minutes", None),
            ("Turn off the PlayStation", None),
            ("What happens if you mute the receiver?", None),
            ("Do not unmute the receiver", None),
        ]:
            self.assertEqual(ht.receiver_request(words, av.ROOM), target, words)
