"""Offline tests for one commissioned viewing session. No real service calls."""

import unittest

import home_tools
import asyncio
from dataclasses import asdict, replace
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
                "Shut off the TV in the Den.",
                "Please put the projector away and raise the screen.",
            ],
            "apple_tv": [
                "Hey Jarvis, turn off the Apple TV!",
                "Turn the AppleTV off.",
                "Can you turn off the Den Apple TV please?",
                "I'm done watching the movie.",
                "We’re through with the film, can you put the projector away?",
                "I'm finished with the film.",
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
            "We’re halfway through with the film. Can you put away the popcorn?",
            "We’re through with the film, can you put the projector away in the other room?",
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
        return state(
            94, source=self.source, power=getattr(self, "power", "ON")
        ).replace(b"</functionrename>", extra.encode() + b"</functionrename>")

    async def control(self, house, command, check):
        check()
        self.log.append(command)
        if command == "panel-status":
            return dict(self.status, area=ROOM)
        if command.startswith("panel-end "):
            return dict(self.result, area=ROOM)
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
                {"startup": 1},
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

    def use_start(self):
        self.policy["viewing"] = replace(PROFILE, startup=True)
        self.status = OFF.copy()
        self.power = "OFF"

    async def test_start_needs_explicit_opt_in_source_and_receiver(self):
        self.assertEqual((await self.request("apple_tv", "start"))["status"], "invalid")
        self.use_start()
        self.assertEqual(viewing.version(self.policy, ORIGIN), 3)
        for value in ("current", "game", "other", None):
            self.assertEqual((await self.request(value, "start"))["status"], "invalid")
        self.assertFalse(self.log)
        self.power = "ON"
        self.assertNotEqual((await self.request("ps5", "start"))["status"], "sent")
        self.power = "OFF"
        self.identity = b"<wrong/>"
        self.assertNotEqual((await self.request("ps5", "start"))["status"], "sent")
        self.assertEqual(self.log, ["view-status"] * 2)
        self.hass.services.async_call.assert_not_awaited()
        self.use_panel()
        self.assertEqual((await self.request("apple_tv", "start"))["status"], "invalid")

    async def test_start_checks_actual_route_and_never_retries(self):
        self.use_start()
        self.status, self.power = ACTIVE.copy(), "ON"
        out = await self.request("apple_tv", "start")
        self.assertTrue(out["already"] and out["selected"])
        self.assertEqual(self.log, ["view-status"])
        self.log.clear()
        self.result = dict(ACTIVE, source="ps5", status="sent")
        out = await self.request("ps5", "start")
        self.assertEqual(out["status"], "sent")
        self.assertFalse(out["selected"])
        self.assertEqual(self.log, ["view-status", "view-start ps5 apple_tv"])
        self.log.clear()
        self.result["status"] = "started"
        # Controller advanced, receiver did not. Never claim a match or retry.
        self.assertEqual((await self.request("ps5", "start"))["status"], "unconfirmed")
        self.assertEqual(self.log, ["view-status", "view-start ps5 apple_tv"])
        self.log.clear()
        self.sent_error = TimeoutError()
        self.assertEqual((await self.request("xbox", "start"))["status"], "unconfirmed")
        self.assertEqual(self.log, ["view-status", "view-start xbox apple_tv"])
        self.hass.services.async_call.assert_not_awaited()

    async def test_only_wake_a_sleeping_player_on_a_verified_matching_route(self):
        self.use_start()
        self.status, self.power = ACTIVE.copy(), "ON"
        self.player.state = "off"
        self.hass.services.async_call = AsyncMock()
        result = await self.request("apple_tv", "start")
        self.assertEqual(result["status"], "sent")
        self.assertTrue(result["player_wake"])
        self.assertEqual(self.log, ["view-status"])
        self.hass.services.async_call.assert_awaited_once_with(
            "remote",
            "send_command",
            {"entity_id": REMOTE, "command": ["wakeup"]},
            blocking=True,
            context=None,
        )
        self.hass.services.async_call.reset_mock()
        self.remote.state = "unavailable"
        self.assertEqual(
            (await self.request("apple_tv", "start"))["status"], "unavailable"
        )
        self.hass.services.async_call.assert_not_awaited()

    async def test_completed_switch_needs_new_receiver_feedback(self):
        self.use_start()
        self.result = dict(ACTIVE, source="xbox", status="started")

        async def select(house, command, check):
            result = await self.control(house, command, check)
            if command == "view-start xbox off":
                self.power = "ON"
                self.source = INPUTS["xbox"][0]
            return result

        with patch.object(savant, "exchange", select):
            result = await self.request("xbox", "start")
        self.assertTrue(result["selected"])
        self.assertEqual(home_tools.startup_ack(result, "xbox"), "Xbox is selected.")
        self.assertIsNone(home_tools.startup_ack(result, "apple_tv"))
        self.assertEqual(self.log, ["view-status", "view-start xbox off"])
        self.hass.services.async_call.assert_not_awaited()

    async def test_paired_source_selection_and_legacy_wake_are_identical(self):
        self.use_start()
        for phrase, source, legacy in (
            ("Hey Jarvis, turn on the Apple TV.", "apple_tv", False),
            ("I asked you to switch the Apple TV on, please.", "apple_tv", True),
            ("Please turn the Xbox on.", "xbox", False),
            ("Switch to the PlayStation five.", "ps5", False),
            ("I want to play PS5.", "ps5", False),
        ):
            self.log.clear()
            self.result = dict(OFF, status="sent", source=source)
            tools = self.tools(phrase, False)
            tools.enable_viewing(startup=True)
            ch = link.Channel()
            ch.reader, ch.writer = self.outgoing.reader, self.incoming
            server = asyncio.create_task(ch.serve("synthetic", self.turn().call))
            try:
                result = await tools.invoke(
                    "television" if legacy else "viewing_session",
                    {"action": "wake", "room": "here"}
                    if legacy
                    else {"action": "start", "source": source},
                )
                self.assertEqual(result["status"], "sent", phrase)
                self.assertEqual(self.log, ["view-status", f"view-start {source} off"])
                self.assertTrue(tools.used)
                self.assertIn(tools.startup_ack, home_tools.START_ACKS)
                self.assertEqual(
                    (
                        await tools.invoke(
                            "viewing_session", {"action": "start", "source": source}
                        )
                    )["status"],
                    "blocked",
                )
            finally:
                self.outgoing.close()
                await asyncio.wait_for(server, 1)
        self.hass.services.async_call.assert_not_awaited()

    async def test_named_source_change_requires_matching_live_source(self):
        self.policy["viewing"] = replace(PROFILE, startup=True)
        for previous, success in [("off", False), ("ps5", False), ("apple_tv", True)]:
            with self.subTest(previous=previous):
                self.status = (
                    OFF.copy() if previous == "off" else dict(ACTIVE, source=previous)
                )
                self.power = "OFF" if previous == "off" else "ON"
                if previous != "off":
                    self.source = INPUTS[previous][0]
                self.result = dict(ACTIVE, source="xbox", status="sent")
                self.log.clear()
                t = self.tools("Switch from Apple TV to the Xbox.", False)
                t.enable_viewing(startup=True)
                t.enable_programs(media=True)
                ch = link.Channel()
                ch.reader, ch.writer = self.outgoing.reader, self.incoming
                server = asyncio.create_task(ch.serve("synthetic", self.turn().call))
                try:
                    row = await t.invoke(
                        "viewing_session", {"action": "start", "source": "xbox"}
                    )
                    self.assertEqual(row["status"], "sent" if success else "changed")
                    self.assertEqual(
                        self.log,
                        ["view-status"]
                        + (["view-start xbox apple_tv"] if success else []),
                    )
                finally:
                    self.outgoing.close()
                    await asyncio.wait_for(server, 1)
        self.hass.services.async_call.assert_not_awaited()

    async def test_transition_cannot_be_injected_or_downgraded(self):
        for words, enabled, extra in [
            ("Switch from Apple TV to Xbox", False, {}),
            ("Switch from the Xbox to Apple TV", True, {}),
            ("Switch from PS5 to Xbox in another room", True, {}),
            ("Switch from Xbox to Xbox", True, {}),
            ("Don't switch from PS5 to Xbox", True, {}),
            ("Switch to Xbox", True, {"_from": "apple_tv"}),
        ]:
            t = self.tools(words, False)
            t.enable_viewing(startup=True)
            t.enable_programs(media=enabled)
            t._exchange = AsyncMock()
            result = await t.invoke(
                "viewing_session", {"action": "start", "source": "xbox", **extra}
            )
            self.assertIn(result["status"], ("invalid", "need_explicit_request"))
            t._exchange.assert_not_awaited()

    async def test_no_start_from_ambiguous_speech_history_or_wrong_target(self):
        self.use_start()
        for phrase in (
            "Don't turn on Apple TV",
            "What if I turn on Apple TV?",
            "Turn on the TV",
            "Turn on Apple TV in another room",
            "Turn on Apple TV and Xbox",
            "Switch to Xbox",
            "Turn off Apple TV",
            "Turn it on",
            "Wake Apple TV only",
            "When I get back turn on Apple TV",
            "Turn on the lights and Apple TV",
        ):
            t = self.tools(phrase, False)
            t.enable_viewing(startup=True)
            t._exchange = AsyncMock()
            out = await t.invoke(
                "viewing_session", {"action": "start", "source": "apple_tv"}
            )
            self.assertEqual(out["status"], "need_explicit_request", phrase)
            t._exchange.assert_not_awaited()
        for delta in ({"state": "partial"}, {"source": "history"}):
            t = self.tools("Turn on Apple TV", False)
            t.enable_viewing(startup=True)
            t.turn.trace.data["user"].update(delta)
            t._exchange = AsyncMock()
            out = await t.invoke("television", {"action": "wake"})
            self.assertEqual(out["status"], "need_explicit_request")
            t._exchange.assert_not_awaited()
        self.assertEqual(
            (await self.turn().call("television", {"action": "wake"}))["status"],
            "blocked",
        )
        self.hass.services.async_call.assert_not_awaited()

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

    def use_panel(self):
        self.panel = viewing.Panel(ROOM, "pe", SPEAKER, DEVICE)
        self.policy["panel"] = self.panel
        self.policy.pop("viewing")
        self.policy.pop("tv_audio")
        self.status = dict(
            status="ready",
            source="apple_tv",
            service_off=False,
            tv_off=False,
            receiver_off=False,
        )
        self.result = dict(
            self.status, status="sent", service_off=True, tv_off=True, receiver_off=True
        )

    async def test_flat_tv_isolated_and_no_receiver_http(self):
        self.use_panel()
        with patch.object(tv_audio, "http", AsyncMock()) as forbidden:
            out = await self.request("apple_tv")
            self.assertEqual(self.log, ["panel-status", "pause", "panel-end apple_tv"])
            self.assertEqual(out, dict(self.result, playback="paused"))
            self.assertNotIn("stow_signals", out)
            self.assertNotIn("projector_off", out)
            forbidden.assert_not_awaited()
        self.log.clear()
        self.status = dict(self.result, status="off")
        self.assertTrue((await self.request())["already"])
        self.assertEqual(self.log, ["panel-status"])
        self.log.clear()
        self.status = dict(ACTIVE)
        self.assertEqual((await self.request())["status"], "unavailable")
        self.assertEqual(self.log, ["panel-status"])

    async def test_concurrent_room_checks_do_not_inherit_the_other_profile(self):
        other = viewing.Panel("Den", "wall", "assist_satellite.wall", "fake-wall")
        common = dict(panel=other, apple_tvs={ROOM: DEVICE, other.room: other.device})
        self.policy.update(common)
        panel_policy = dict(
            self.policy,
            room=other.room,
            device_id=other.speaker,
            satellite_id=other.satellite,
        )
        wall = self.house.for_origin(panel_policy, lambda: None)
        turn = HouseholdTurn(wall, NS(suppress_listening=False), None, lambda: None)
        turn.origin = (other.speaker, other.satellite, other.room)
        entered = asyncio.Event()
        release = asyncio.Event()

        def devices(hass, device, room):
            return (
                (PEER, REMOTE)
                if device == DEVICE
                else ("media_player.wall", "remote.wall")
            )

        async def exchange(house, command, check):
            check()
            if command == "panel-status":
                entered.set()
                await asyncio.wait_for(release.wait(), 1)
                return dict(
                    area=other.room,
                    status="off",
                    tv_off=True,
                    receiver_off=True,
                    service_off=True,
                )
            self.assertEqual(command, "view-status")
            await asyncio.wait_for(entered.wait(), 1)
            release.set()
            return OFF

        with (
            patch("fixture_house.television.entities", side_effect=devices),
            patch.object(savant, "exchange", exchange),
        ):
            projection, panel = await asyncio.gather(
                self.request(action="status"),
                turn.call("viewing_session", {"action": "status"}),
            )
        self.assertEqual(projection["status"], "ok")
        self.assertEqual(panel["status"], "ok")
        self.assertIn("projector_off", projection)
        self.assertNotIn("projector_off", panel)
        self.assertIn("tv_off", panel)
        self.assertNotIn("tv_off", projection)
        self.assertNotIn("area", panel)
        self.hass.services.async_call.assert_not_awaited()
        with self.assertRaises(viewing.Refusal):
            viewing.signals(dict(panel, area="Other"), other.room)

    async def test_panel_console_and_incompatible_requests(self):
        self.use_panel()
        self.status["source"] = self.result["source"] = "switch"
        for src in ("apple_tv", "ps5", "xbox"):
            self.assertIn(
                (await self.request(src))["status"], ("other_input", "invalid")
            )
        self.log.clear()
        out = await self.request("game")
        self.assertEqual(out, self.result)
        self.assertEqual(self.log, ["panel-status", "panel-end switch"])
        self.hass.services.async_call.assert_not_awaited()
        self.log.clear()
        self.status["source"] = "ps5"
        self.assertEqual((await self.request("current"))["status"], "changed")
        self.assertEqual(self.log, ["panel-status"])

    async def test_distinct_bindings_and_single_local_target(self):
        alt = viewing.Panel("Den", "wall", "assist_satellite.wall", "fake-wall")
        policy = dict(
            self.policy, panel=alt, apple_tvs={ROOM: DEVICE, "Den": "fake-wall"}
        )
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            path = folder / "panel.json"
            path.write_text(json.dumps(asdict(alt)))
            path.chmod(0o600)
            self.assertEqual(viewing.load_panel(folder, policy), alt)
            with self.assertRaises(ValueError):
                viewing.load_panel(folder, self.policy)
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                viewing.load_panel(folder, policy)
        self.assertEqual(viewing.version(policy, ORIGIN), 1)
        self.assertEqual(
            viewing.version(policy, ("wall", "assist_satellite.wall", "Den")), 2
        )
        self.assertIsNone(viewing.version(policy, ("wall", SPEAKER, "Den")))
        self.assertIsNone(viewing.version(policy, ("pe", SPEAKER, "Den")))
        self.assertIsNone(viewing.version(policy, None))
        self.policy["panel"] = viewing.Panel(ROOM, "pe", SPEAKER, DEVICE)
        self.assertEqual((await self.request())["status"], "blocked")
        self.assertFalse(self.log)

    async def test_panel_rejects_projector_speech_and_cross_room(self):
        for text in (
            "Raise the screen",
            "Turn off the projector",
            "Turn off the TV in the Den",
            "Switch the PS5 off",
            "Turn off the switch",
            "Turn the switch off",
            "Turn off the TV and put it away",
        ):
            tools = self.tools(text, False)
            tools.enable_viewing(panel=True)
            tools._exchange = AsyncMock()
            result = await tools.invoke("viewing_session", {"action": "end"})
            self.assertEqual(result["status"], "need_explicit_request", text)
            tools._exchange.assert_not_awaited()
        for text, source in (
            ("Turn off my Nintendo Switch", "switch"),
            ("I'm done playing Switch.", "switch"),
            ("Switch off the TV", "current"),
            ("Turn off the Apple TV.", "apple_tv"),
        ):
            tools = self.tools(text, False)
            tools.enable_viewing(panel=True)
            tools._exchange = AsyncMock(return_value={"status": "unconfirmed"})
            await tools.invoke("viewing_session", {"action": "end"})
            self.assertEqual(tools._exchange.await_args.args[1]["source"], source)
        self.assertIsNone(
            home_tools.viewing_request("Turn off the Nintendo Switch", "Den")
        )

    async def test_acknowledgment_needs_verified_feedback(self):
        self.use_panel()
        cases = [
            (dict(self.result, playback="idle"), "Done."),
            (dict(self.result, playback="paused"), "Done."),
            (dict(self.result, playback="off"), "Done."),
            (dict(self.result, playback="idle", tv_off=False), "Switching off."),
            (dict(self.result, playback="idle", receiver_off=False), "Switching off."),
            (dict(self.result, playback="unavailable"), None),
            (dict(self.result, playback="unconfirmed"), None),
            (dict(self.result, playback="paused", status="unconfirmed"), None),
            (dict(OFF, status="sent", source="apple_tv", playback="idle"), "Done."),
            (
                dict(OFF, status="sent", source="ps5", stow_signals=False),
                "Switching off.",
            ),
            (dict(OFF, status="sent", source="ps5"), "Done."),
            (dict(OFF, status="ok", already=True), "Already off."),
            (dict(OFF, status="unavailable"), None),
            (dict(self.result, playback="untrusted data"), None),
            ({"status": "sent"}, None),
        ]
        for result, expected in cases:
            with self.subTest(result=result):
                self.assertEqual(
                    home_tools.shutdown_ack(result, panel="tv_off" in result), expected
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
