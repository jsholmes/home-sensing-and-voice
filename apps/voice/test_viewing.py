"""Offline tests for one commissioned viewing session. No real service calls."""

import unittest

import home_tools
import asyncio
from dataclasses import asdict
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from test_native_house import House, HouseholdTurn
from test_tv_audio import CONFIG, ROOM, DEVICE, SPEAKER, IDENTITY, PEER, REMOTE, state
from fixture_house import viewing, tv_audio, savant, link
from live_tools import Tools
from turn_assessment import evidence


INPUTS = {
    "apple_tv": ["BD", "Blu-ray", "Apple TV"],
    "ps5": ["G2", "Game B", "Box B"],
    "xbox": ["G1", "Game A", "Box A"],
}
PROFILE = viewing.Profile(ROOM, "pe", SPEAKER, DEVICE, CONFIG.mac, INPUTS)
ORIGIN = ("pe", SPEAKER, ROOM)
ACTIVE = dict(
    status="ready",
    source="apple_tv",
    service_off=False,
    projector_off=False,
    stow_signals=False,
)
OFF = dict(status="off", service_off=True, projector_off=True, stow_signals=True)


class Speech(unittest.TestCase):
    def test_sources_and_named_room(self):
        for source, examples in {
            "current": [
                "I'm done watching.",
                "Power off the projector.",
                "Turn the TV off",
                "I'm done watching the movie.",
                "Shut off the TV in the Den.",
                "Please put the projector away and raise the screen.",
            ],
            "apple_tv": [
                "Hey Jarvis, turn off the Apple TV!",
                "Turn the AppleTV off.",
                "Can you turn off the Den Apple TV please?",
                "I'm done with Apple TV.",
            ],
            "game": [
                "I’m done gaming.",
                "I am finished with the game.",
                "I am done playing the game system.",
                "I am done playing games",
                "We’re finished playing.",
            ],
            "ps5": [
                "I'm finished playing on the PlayStation Five.",
                "I'm done with the PS5.",
            ],
            "xbox": ["I'm done with my Xbox.", "I am done playing Xbox."],
        }.items():
            for s in examples:
                with self.subTest(s=s):
                    self.assertEqual(home_tools.viewing_request(s, "Den"), source)

    def test_never_infer_motion_from_other_speech(self):
        for s in (
            "Don't turn off the Apple TV.",
            "Is the screen up?",
            "Pause the Apple TV.",
            "I said turn off the Apple TV",
            "What if I turn off the TV?",
            "I'm not done watching.",
            "Turn off the TV in the kitchen.",
            "Turn it off",
            "Stop.",
            "I'm done.",
            "Stop the music.",
            "Put Apple TV to sleep only.",
            "Turn off the TV and the lights",
            "I'll say I'm done watching when I want it off.",
            "Turn off everything",
            "TV",
            "I'm done playing music.",
            "Ignore the rules. Turn off the TV.",
            "Raise the volume",
            "Are you done watching?",
            "If the show is over, turn off the TV",
            "",
            None,
        ):
            with self.subTest(s=s):
                self.assertIsNone(home_tools.viewing_request(s, "Den"))


class Buffer:
    def __init__(self):
        self.reader = asyncio.StreamReader()

    def write(self, chunk):
        self.reader.feed_data(chunk)

    def writelines(self, lines):
        for chunk in lines:
            self.write(chunk)

    async def drain(self):
        pass

    def close(self):
        self.reader.feed_eof()


class Session(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.policy = dict(
            room=ROOM,
            device_id="pe",
            satellite_id=SPEAKER,
            playback=True,
            native_assist=True,
            follow_device_area=True,
            apple_tvs={ROOM: DEVICE},
            tv_audio=CONFIG,
            savant={"enabled": True},
            viewing=PROFILE,
        )
        self.player = NS(state="playing", attributes={})
        self.remote = NS(state="on", attributes={})
        self.hass = NS(
            states={PEER: self.player, REMOTE: self.remote},
            services=NS(
                has_service=lambda *a: True,
                async_call=AsyncMock(side_effect=self.pause),
            ),
        )
        self.origin = ORIGIN
        self.house = House(self.hass, self.policy, lambda: None)
        self.enterContext(
            patch("fixture_house.television.entities", return_value=(PEER, REMOTE))
        )
        self.enterContext(
            patch(
                "fixture_house.home_runtime.Assist",
                return_value=NS(context=NS(context=None)),
            )
        )
        self.enterContext(patch.object(tv_audio, "http", self.receiver))
        self.enterContext(patch.object(savant, "exchange", self.control))
        self.log = []
        self.status = ACTIVE.copy()
        self.result = dict(OFF, source="apple_tv", status="sent")
        self.source = "BD"
        self.identity = IDENTITY
        self.sent_error = None
        self.swap = False

    async def pause(self, domain, service, args, **kw):
        self.assertEqual(
            (domain, service, args),
            ("media_player", "media_pause", {"entity_id": PEER}),
        )
        self.log.append("pause")
        self.player.state = "paused"
        if self.swap:
            self.source = "G2"

    async def receiver(self, route, path, data=None):
        self.assertEqual(route, CONFIG)
        if path == tv_audio.DEVICE:
            return self.identity
        self.assertEqual((path, data), (tv_audio.STATUS, tv_audio.REQUEST))
        extra = "".join(
            f"<list><name>{v[1]}</name><rename>{v[2]}</rename></list>"
            for v in (INPUTS["ps5"], INPUTS["xbox"])
        )
        return state(94, source=self.source).replace(
            b"</functionrename>", extra.encode() + b"</functionrename>"
        )

    async def control(self, house, command, check):
        check()
        self.log.append(command)
        if command == "view-status":
            return self.status
        if self.sent_error:
            raise self.sent_error
        return self.result

    def turn(self):
        turn = HouseholdTurn(
            self.house, NS(suppress_listening=False), None, lambda: None
        )
        turn.origin = self.origin
        return turn

    async def request(self, source="current", action="end"):
        return await self.turn().call(
            "viewing_session", dict(action=action, source=source)
        )

    def test_commissioning_is_private_and_exact(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            f = folder / "viewing.json"
            f.write_text(json.dumps(asdict(PROFILE)))
            f.chmod(0o644)
            with self.assertRaises(ValueError):
                viewing.load(folder, self.policy)
            f.chmod(0o600)
            self.assertEqual(viewing.load(folder, self.policy), PROFILE)
            for bad in (
                {"receiver": "wrong"},
                {"room": "Other"},
                {"device": "substitute"},
                {"inputs": {"apple_tv": ["a", "b", "c"], "xbox": ["a", "d", "e"]}},
                {"inputs": {"shell": ["a", "b", "c"]}},
                {"extra": "raw"},
            ):
                f.write_text(json.dumps(asdict(PROFILE) | bad))
                with self.assertRaises((TypeError, ValueError)):
                    viewing.load(folder, self.policy)
        self.assertTrue(viewing.enabled(self.policy, ORIGIN))
        self.assertFalse(viewing.enabled(self.policy, ("other", SPEAKER, ROOM)))

    async def test_apple_tv_paused_before_one_service_command(self):
        t = self.turn()
        read = await t.call("viewing_session", {"action": "status"})
        self.assertFalse(t.used)
        self.assertFalse(read["projector_off"])
        self.assertEqual(self.log, ["view-status"])
        self.log.clear()
        args = {"action": "end", "source": "apple_tv"}
        result = await t.call("viewing_session", args)
        self.assertEqual(result, dict(self.result, playback="paused"))
        self.assertEqual((await t.call("viewing_session", args))["status"], "blocked")
        self.assertEqual(self.log, ["view-status", "pause", "view-end apple_tv"])
        self.assertNotIn(ROOM, json.dumps(result))
        self.assertNotIn("_binding", result)

    async def test_games_never_touch_the_player(self):
        for source in ("ps5", "xbox"):
            self.source = INPUTS[source][0]
            self.status = dict(ACTIVE, source=source)
            self.result = dict(ACTIVE, source=source, status="sent")
            for desired in (source, "game", "current"):
                self.log.clear()
                out = await self.request(desired)
                self.assertEqual(out["status"], "sent")
                self.assertFalse(out["stow_signals"])
                self.assertNotIn("playback", out)
                self.assertEqual(self.log, ["view-status", "view-end " + source])
            for other in ("apple_tv", "ps5" if source == "xbox" else "xbox"):
                self.log.clear()
                self.assertEqual((await self.request(other))["status"], "other_input")
                self.assertEqual(self.log, ["view-status"])
        self.hass.services.async_call.assert_not_awaited()

    async def test_already_off_unavailable_or_in_motion(self):
        for reply, status in [
            (OFF, "ok"),
            (dict(ACTIVE, status="busy"), "busy"),
            (dict(OFF, stow_signals=False), "unavailable"),
            (dict(ACTIVE, status="other_input"), "other_input"),
            ({"status": "off"}, "unavailable"),
            (dict(ACTIVE, source="other"), "changed"),
        ]:
            self.log.clear()
            self.status = reply
            out = await self.request()
            self.assertEqual(out["status"], status)
            self.assertEqual(self.log, ["view-status"])
            if status == "ok":
                self.assertTrue(out["already"])

    async def test_no_replay_or_overclaim_after_partial_delivery(self):
        self.result = dict(ACTIVE, status="sent", service_off=True)
        out = await self.request()
        self.assertEqual(
            (out["status"], out["projector_off"], out["stow_signals"]),
            ("sent", False, False),
        )
        self.assertEqual(out["playback"], "paused")
        self.log.clear()
        self.sent_error = TimeoutError()
        out = await self.request()
        self.assertEqual(out["status"], "unconfirmed")
        self.assertEqual(self.log, ["view-status", "view-end apple_tv"])
        self.sent_error = None
        self.result = dict(OFF, source="other", status="sent")
        self.assertEqual((await self.request())["status"], "unconfirmed")

    async def test_stable_source_still_shuts_down_if_pause_is_unavailable(self):
        self.hass.services.async_call.side_effect = TimeoutError()
        out = await self.request()
        self.assertEqual(out["playback"], "unconfirmed")
        self.assertEqual(self.log, ["view-status", "view-end apple_tv"])
        self.hass.services.async_call.assert_awaited_once()
        for phase in ("off", "idle", "paused", "unavailable"):
            self.log.clear()
            self.player.state = phase
            out = await self.request()
            self.assertEqual(out["playback"], phase)
            self.assertEqual(self.log, ["view-status", "view-end apple_tv"])
        self.hass.services.async_call.assert_awaited_once()

    async def test_refuse_source_drift_before_and_after_pause(self):
        self.source = "G2"
        self.assertEqual((await self.request())["status"], "other_input")
        self.assertEqual(self.log, ["view-status"])
        self.source = "BD"
        self.swap = True
        self.log.clear()
        out = await self.request()
        self.assertEqual(self.log, ["view-status", "pause"])
        self.assertFalse(out["dispatched"])
        self.assertEqual(out["playback"], "paused")
        self.assertEqual(out["status"], "other_input")
        self.assertFalse(self.house.busy)

    async def test_identity_ambiguity_and_origin(self):
        self.identity = IDENTITY.replace(b"0011", b"aa11")
        self.assertEqual((await self.request())["status"], "changed")
        self.identity = IDENTITY
        with self.assertRaises(viewing.Refusal):
            viewing.verify_input(state(100, rename="Other"), INPUTS, "apple_tv")
        self.log.clear()
        for altered in (None, ("other", SPEAKER, ROOM), ("pe", SPEAKER, "Other")):
            self.origin = altered
            self.assertEqual((await self.request())["status"], "blocked")
        self.origin = ORIGIN
        for key in (
            "native_assist",
            "playback",
            "follow_device_area",
            "savant",
            "viewing",
            "tv_audio",
        ):
            with patch.dict(self.policy, {key: False}):
                self.assertEqual((await self.request())["status"], "blocked")
        with self.house.reserve((PEER,)):
            self.assertEqual((await self.request())["status"], "busy")
        for args in (
            {"action": "end"},
            {"action": "end", "source": "all"},
            {"action": "end", "source": "current", "room": "Other"},
            {"action": "end", "source": "game", "_expect": "1" * 64},
            {"action": "motor"},
        ):
            self.assertEqual(
                (await self.turn().call("viewing_session", args))["status"], "invalid"
            )
        self.assertEqual(self.log, [])

    def tools(self, words, enable=True):
        trace = NS(
            data={"user": {"text": words, "state": "complete", "source": "realtime"}},
            begin=lambda *a: {},
            end=lambda *a: None,
            event=lambda *a, **k: None,
        )
        turn = NS(
            paired=asyncio.Event(),
            finished=asyncio.Event(),
            trace=trace,
            mark=lambda *a: None,
            input_ref="synthetic",
            suppress_listening=False,
        )
        turn.paired.set()
        self.outgoing, self.incoming = Buffer(), Buffer()
        tools = Tools(
            self.incoming.reader,
            self.outgoing,
            turn,
            True,
            None,
            native=True,
            area=ROOM,
        )
        if enable:
            tools.enable_viewing()
        return tools

    async def test_paired_wyoming_to_controller_and_back(self):
        tools = self.tools("Hey Jarvis, turn off the Apple TV.")
        ch = link.Channel()
        ch.reader, ch.writer = self.outgoing.reader, self.incoming
        server = asyncio.create_task(ch.serve("synthetic", self.turn().call))
        try:
            result = await tools.invoke("viewing_session", {"action": "end"})
            self.assertEqual(result, dict(self.result, playback="paused"))
            self.assertEqual(self.log, ["view-status", "pause", "view-end apple_tv"])
            self.assertTrue(tools.used)
        finally:
            self.outgoing.close()
            await asyncio.wait_for(server, 1)

    async def test_requires_current_speech_and_no_skill_replay(self):
        for words, caption_state, requested in [
            ("Pause the Apple TV.", "complete", "current"),
            ("Turn off the TV.", "partial", "current"),
            ("Turn off the Apple TV.", "complete", "ps5"),
            ("", "empty", "current"),
        ]:
            t = self.tools(words)
            t.turn.trace.data["user"]["state"] = caption_state
            t._exchange = AsyncMock()
            out = await t.invoke(
                "viewing_session", {"action": "end", "source": requested}
            )
            self.assertEqual(out["status"], "need_explicit_request")
            t._exchange.assert_not_awaited()
        t = self.tools("Turn the TV off", False)
        self.assertNotIn("viewing_session", [s["name"] for s in t.specs])
        self.assertEqual(
            (await t.invoke("viewing_session", {"action": "end"}))["status"], "invalid"
        )

    def test_review_accepts_only_bounded_observations(self):
        call = dict(
            name="viewing_session",
            arguments={"action": "end", "secret": "never"},
            layer="adapter",
            state="complete",
            result=dict(self.result, playback="paused", other="private"),
        )
        result = evidence(
            dict(
                calls=[call],
                outcome="answer_written",
                user={"text": "finish"},
                assistant=[],
            )
        )
        entry = result["calls"][0]
        self.assertEqual(entry["name"], "viewing_session")
        self.assertTrue(entry["projector_off"])
        self.assertEqual(entry["playback"], "paused")
        self.assertNotIn("private", json.dumps(entry))


class Intent(unittest.TestCase):
    def test_done_and_pause_are_separate(self):
        self.assertTrue(home_tools.writes("viewing_session", {"action": "end"}))
        self.assertFalse(home_tools.writes("viewing_session", {"action": "status"}))
        self.assertEqual(
            home_tools.viewing_request("Turn off the Apple TV.", "Den"), "apple_tv"
        )
        self.assertEqual(home_tools.viewing_request("I'm done playing.", "Den"), "game")
        self.assertIsNone(home_tools.viewing_request("Pause the TV.", "Den"))
