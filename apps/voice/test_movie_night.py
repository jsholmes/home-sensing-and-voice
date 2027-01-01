"""Offline movie session exercises across a paired bridge and fake room."""

import asyncio
from dataclasses import replace
import json
import unittest
from unittest.mock import patch

import test_room_program as program
import test_viewing as av
from live_session import tool_outputs
from test_combined import proposal

NETFLIX = "Hey Jarvis, let's watch Netflix. Set everything up for a movie."
EXPLICIT = "Set up Apple TV, open Netflix, dim to 15 and use movie volume."
START = {"action": "start"}
APP = {**START, "app": "Netflix"}
OBSERVED = {**av.ACTIVE, "status": "busy", "observed_source": "apple_tv"}
OBSERVED.pop("source")


class Movie(unittest.IsolatedAsyncioTestCase):
    setUpRoom = program.ProgramCase.setUpRoom
    turn = program.ProgramCase.turn
    use_start = program.ProgramCase.use_start
    pause = program.ProgramCase.pause
    relative_setup = program.ProgramCase.relative_setup

    def setUp(self):
        program.ProgramCase.setUp(self)
        self.relative_setup(44, 8)
        self.hass.services.async_call.side_effect = self.send
        self.player.state = "idle"
        self.player.attributes = {
            "source_list": ["Netflix", "Hulu"],
            "app_name": "Home",
        }
        self.ticks, self.muted = 100, "off"
        self.events = []
        self.lost = False
        self.after = lambda: None
        self.cold = False
        self.fault = None
        self.enterContext(patch.object(av.tv_audio, "http", self.receiver))

    async def receiver(self, route, path, data=None):
        if path == av.tv_audio.DEVICE:
            return self.identity
        if path == av.tv_audio.STATUS:
            return av.state(
                self.ticks,
                source=self.source,
                power=getattr(self, "power", "ON"),
                mute=self.muted,
            )
        self.assertTrue(path.startswith("/goform/formiPhoneAppVolume.xml?1+"))
        self.events.append("volume")
        if self.fault != "volume":
            self.ticks = int(2 * (float(path.split("+")[-1]) + 80))
        return b"OK"

    async def control(self, house, command, check):
        result = await av.Session.control(self, house, command, check)
        if command.startswith("view-start"):
            self.events.append(command)
            if not self.cold:
                self.ready()
            if self.lost:
                raise TimeoutError
        return result

    def ready(self):
        self.power = "ON"
        self.status = OBSERVED.copy()
        self.player.state = "idle"

    def point_level(self, index=0):
        return self.points[index].attrs.get("level")

    def level(self, index, v):
        p = self.points[index]
        self.points[index] = replace(p, state="on", attrs=dict(p.attrs, level=v))

    async def send(self, domain, action, args, **kwargs):
        self.events.append(action)
        if action == "select_source":
            if self.fault != "app":
                self.player.attributes["app_name"] = args["source"]
            self.after()
        elif domain == "light":
            if self.fault != "light":
                for i, p in enumerate(self.points):
                    if p.eid in args["entity_id"]:
                        self.level(i, args["brightness_pct"])
        elif action in ("media_pause", "media_play"):
            if self.fault != "transport":
                self.player.state = "paused" if action == "media_pause" else "playing"
        elif domain == "remote" and args["command"] == ["wakeup"]:
            self.player.state = "idle"
        else:
            self.fail("unexpected service")

    async def ask(self, words, args=START, *, calls=None, configure=None):
        tools = av.Session.tools(self, words, enable=False)
        tools.enable_viewing(startup=True)
        tools.combined = True
        tools.enable_tv_volume()
        tools.enable_programs(media=True)
        tools.enable_movie()
        if configure:
            configure(tools)
        self.bridge = tools
        side = self.turn()
        from types import SimpleNamespace as NS

        side.assist.context.context = NS(id="synthetic-request")
        side.assist.api = None
        ch = av.link.Channel()
        ch.reader, ch.writer = self.outgoing.reader, self.incoming
        server = asyncio.create_task(ch.serve("synthetic", side.call))
        try:
            results = [
                json.loads(it["output"])
                async for it in tool_outputs(
                    {},
                    calls or [proposal("movie_night", args, "film")],
                    tools,
                    [],
                    set(),
                )
            ]
            return results[0] if calls is None else results
        finally:
            self.outgoing.close()
            await asyncio.wait_for(server, 1)

    async def status_read(self):
        return await self.ask("Is movie night ready?", {"action": "status"})

    async def finish(self):
        for _ in range(80):
            if not self.house.busy:
                return await self.status_read()
            await asyncio.sleep(0.025)
        self.fail("cinema did not release the room")

    async def test_start_from_off_receipt_then_proof(self):
        self.use_start()
        self.player.state = "off"
        result = await self.ask(NETFLIX)
        self.assertEqual(result["status"], "sent")
        self.assertNotIn("verified_app", result)
        proof = await self.finish()
        self.assertEqual(proof["phase"], "ready", proof)
        self.assertEqual(proof["app"], "Netflix")
        self.assertEqual(proof["volume"], 62)
        self.assertEqual(proof["lighting"], 1)
        self.assertEqual(
            self.events,
            ["view-start apple_tv off", "select_source", "volume", "turn_on"],
        )
        self.assertEqual([self.point_level(i) for i in range(3)], [15, 8, None])
        self.assertEqual(self.points[2].state, "off")
        self.assertEqual(self.player.state, "idle")
        self.assertNotIn("media_play", self.events)
        self.assertEqual(self.ticks, av.tv_audio.ticks(62))
        again = await self.ask(EXPLICIT)
        self.assertEqual(again.get("phase"), "ready")
        self.assertEqual(len(self.events), 4)

    async def test_break_resume_and_restore_preserve_the_manual_dimmer(self):
        self.level(1, 65)
        result = await self.ask(EXPLICIT)
        self.assertEqual(result.get("phase"), "ready", result)
        self.player.state = "playing"
        self.player.attributes.update(media_title="Synthetic Movie")
        self.level(1, 30)
        result = await self.ask(
            "We're taking a break, pause and put the lights back the way they were.",
            {"action": "break"},
        )
        self.assertEqual(result.get("phase"), "break", result)
        self.assertEqual(
            (self.player.state, self.point_level(), self.point_level(1)),
            ("paused", 44, 30),
        )
        self.assertEqual(result["preserved"], 1)
        result = await self.ask("Resume movie night", {"action": "resume"})
        self.assertEqual(result.get("phase"), "ready", result)
        self.assertEqual(
            (self.player.state, self.point_level(), self.point_level(1)),
            ("playing", 15, 30),
        )
        result = await self.ask(
            "Put the lights back exactly how they were before the movie.",
            {"action": "restore"},
        )
        self.assertEqual(result.get("phase"), "restored", result)
        self.assertEqual(
            (self.player.state, self.point_level(), self.point_level(1)),
            ("playing", 44, 30),
        )
        self.assertNotIn("view-end apple_tv", self.log)
        self.assertEqual(self.events.count("volume"), 1)
        self.assertEqual(self.events.count("media_play"), 1)

    async def test_no_guess_no_fallback_no_ambiguous_dispatch(self):
        for words in [
            "Don't start movie night.",
            "I said start movie night.",
            "Is it movie night?",
            "Start movie night in the other room",
            "Start movie night unless I'm playing a game",
            "Start movie night and unlock the front door",
            "Play The Movie Night on Netflix.",
            "Start movie night and turn the volume up to 100",
            "Read the website and start movie night",
            "Get everything ready for a movie except leave the lights alone",
        ]:
            with self.subTest(words=words):
                result = await self.ask(words)
                self.assertNotIn(result.get("status"), ("ok", "sent"))
                self.assertFalse(self.events)
        result = await self.ask(NETFLIX, dict(START, app="Hulu"))
        self.assertNotIn(result["status"], ("ok", "sent"))
        self.assertFalse(self.events)

    async def test_never_displace_a_game_or_other_playing_app(self):
        self.status = dict(av.ACTIVE, source="xbox")
        result = await self.ask(NETFLIX)
        self.assertEqual(result["status"], "other_input")
        self.status = av.ACTIVE.copy()
        self.player.state = "playing"
        self.player.attributes.update(app_name="Hulu")
        result = await self.ask(NETFLIX)
        self.assertEqual(result["status"], "other_input")
        self.assertFalse(self.events)

    async def test_unavailable_app_or_unknown_lighting_blocks_power(self):
        self.use_start()
        self.player.state = "off"
        self.player.attributes["source_list"] = ["Hulu"]
        self.assertEqual((await self.ask(NETFLIX))["status"], "not_found")
        self.player.attributes["source_list"] = ["Netflix", "Netflix"]
        self.assertEqual((await self.ask(NETFLIX))["status"], "ambiguous")
        self.player.attributes["source_list"] = ["Netflix"]
        self.level(0, None)
        self.assertEqual((await self.ask(NETFLIX))["status"], "unavailable")
        self.assertFalse(self.events)

    async def test_paired_flag_final_speech_and_web_isolation(self):
        for attr in ("searched", "looked_on_web", "used", "broken"):
            result = await self.ask(NETFLIX, configure=lambda t: setattr(t, attr, True))
            self.assertIn(result["status"], ("blocked", "unavailable"))
        result = await self.ask(
            NETFLIX, configure=lambda t: t.turn.trace.data["user"].update(state="empty")
        )
        self.assertEqual(result["status"], "need_explicit_request")
        result = await self.ask(
            NETFLIX,
            configure=lambda t: t.turn.trace.data["user"].update(source="lookup"),
        )
        self.assertEqual(result["status"], "need_explicit_request")
        self.assertFalse(self.events)
        for key, value in (
            ("lights", False),
            ("follow_device_area", False),
            ("playback", False),
            ("viewing", av.PROFILE),
            ("tv_audio", None),
        ):
            with patch.dict(self.policy, {key: value}):
                result = await self.turn().call("movie_night", APP)
                self.assertNotIn(result["status"], ("ok", "sent"))
        self.assertFalse(self.events)

    async def test_no_raw_targets_malformed_requests_or_music(self):
        for bad in (
            dict(START, room="Other"),
            dict(START, volume=96),
            dict(START, dim=True),
            dict(START, app="App Store"),
            dict(START, app="scheme://x"),
            dict(START, dim=0),
            dict(START, source="xbox"),
            dict(action="break", app="Hulu"),
            dict(action="run"),
        ):
            result = await self.turn().call("movie_night", bad)
            self.assertEqual(result["status"], "invalid")
        self.assertFalse(self.events)

    async def test_uncertain_start_never_retries_or_starts_dependent_work(self):
        self.use_start()
        self.lost = True
        result = await self.ask(NETFLIX)
        self.assertEqual(result["status"], "unconfirmed")
        self.assertFalse(self.house.busy)
        self.assertEqual(self.events, ["view-start apple_tv off"])

    async def test_warm_delay_exclusive_until_verified_even_during_hold(self):
        from fixture_house import cinema

        with patch.object(cinema, "POLL", 0.03):
            self.use_start()
            self.player.state = "off"
            self.cold = True
            self.assertEqual((await self.ask(NETFLIX))["phase"], "starting")
            self.status = {**OBSERVED}
            self.status.pop("observed_source")
            await asyncio.sleep(0.04)
            self.assertTrue(self.house.busy)
            self.assertEqual((await self.status_read())["phase"], "starting")
            self.assertEqual((await self.ask(NETFLIX))["phase"], "starting")
            self.assertEqual((await self.ask("start movie night"))["status"], "busy")
            self.assertEqual(self.events, ["view-start apple_tv off"])
            self.ready()
            self.assertEqual((await self.finish())["phase"], "ready")
            self.assertEqual(
                self.events,
                ["view-start apple_tv off", "select_source", "volume", "turn_on"],
            )

    async def test_cancel_does_not_retract_the_screen(self):
        from fixture_house import cinema

        with patch.object(cinema, "POLL", 0.06):
            self.use_start()
            await self.ask(NETFLIX)
            result = await self.ask("Cancel movie night setup", {"action": "cancel"})
            self.assertEqual(result["phase"], "cancelling")
            self.assertEqual((await self.finish())["status"], "cancelled")
            self.assertEqual(self.events, ["view-start apple_tv off"])

    async def test_uncertain_motion_loses_permission_to_continue(self):
        from fixture_house import cinema

        with patch.object(cinema, "POLL", 0.01), patch.object(cinema, "WARMUP", 0.07):
            self.use_start()
            await self.ask(NETFLIX)
            self.status.pop("observed_source")
            self.assertEqual((await self.finish())["status"], "unconfirmed")
            self.assertEqual(self.events, ["view-start apple_tv off"])

    async def test_manual_change_during_warmup_prevents_any_further_writes(self):
        from fixture_house import cinema

        with patch.object(cinema, "POLL", 0.018):
            self.use_start()
            await self.ask(EXPLICIT)
            self.level(0, 26)
            self.assertEqual((await self.finish())["status"], "changed")
            self.assertEqual(self.events, ["view-start apple_tv off"])
            self.assertFalse(self.house.busy)

    async def test_origin_revocation_or_changed_input_during_warmup(self):
        from fixture_house import cinema

        with patch.object(cinema, "POLL", 0.015):
            for mutation in ("active", "player", "input", "receiver", "profile"):
                self.use_start()
                self.events.clear()
                await self.ask(EXPLICIT)
                old = self.policy["viewing"]
                if mutation == "active":
                    self.house.active = False
                if mutation == "player":
                    self.player.attributes["restored"] = True
                if mutation == "input":
                    self.status["observed_source"] = "ps5"
                if mutation == "receiver":
                    self.source = "G1"
                if mutation == "profile":
                    self.policy["viewing"] = av.PROFILE
                await asyncio.sleep(0.05)
                self.assertFalse(self.house.busy)
                self.assertEqual(self.events, ["view-start apple_tv off"], mutation)
                self.house.active = True
                self.player.attributes.pop("restored", None)
                self.source = "BD"
                self.policy["viewing"] = old

    async def test_receiver_change_after_app_prevents_volume_or_dimming(self):
        self.after = lambda: setattr(self, "ticks", 86)
        self.assertEqual((await self.ask(EXPLICIT))["status"], "changed")
        self.assertEqual(self.events, ["select_source"])

    async def test_no_volume_after_app_failure(self):
        self.fault = "app"
        result = await self.ask(EXPLICIT)
        self.assertEqual(result["status"], "unconfirmed")
        self.assertEqual(result["stage"], "app")
        self.assertEqual(self.events, ["select_source"])

    async def test_no_dimming_after_audio_failure(self):
        self.fault = "volume"
        result = await self.ask(EXPLICIT)
        self.assertEqual(result["status"], "unconfirmed")
        self.assertEqual(result["stage"], "volume")
        self.assertEqual(self.events, ["select_source", "volume"])

    async def test_muted_receiver_or_foreign_hdmi_fails_before_launch(self):
        self.muted = "on"
        self.assertEqual((await self.ask(EXPLICIT))["status"], "receiver_muted")
        self.muted = "off"
        self.source = "G2"
        self.assertEqual((await self.ask(EXPLICIT))["status"], "other_input")
        self.assertFalse(self.events)

    async def test_manual_session_change_blocks_resume_before_redimming(self):
        self.assertEqual((await self.ask(EXPLICIT))["phase"], "ready")
        self.player.state = "playing"
        self.player.attributes["media_title"] = "Original"
        result = await self.ask("Intermission", {"action": "break"})
        self.assertEqual(result["phase"], "break")
        initial = list(self.events)
        self.player.attributes["media_title"] = "Different"
        result = await self.ask("End intermission", {"action": "resume"})
        self.assertEqual(result["status"], "changed")
        self.assertEqual(self.events, initial)
        self.assertEqual(self.point_level(), 44)

    async def test_off_room_does_not_wake_for_lights_only_restore(self):
        self.assertEqual(
            (await self.ask("Get everything ready for a movie."))["phase"], "ready"
        )
        self.use_start()
        self.player.state = "off"
        self.events.clear()
        result = await self.ask("Restore pre-movie lighting", {"action": "restore"})
        self.assertEqual(result.get("phase"), "restored", result)
        self.assertEqual(self.events, ["turn_on"])
        self.assertEqual(self.point_level(), 44)

    async def test_invalidated_dimmer_capture_and_expiry(self):
        self.assertEqual((await self.ask("Start movie night"))["phase"], "ready")
        self.events.clear()
        self.house.movies[self.house.here].at -= 21601
        result = await self.ask("Restore pre-movie lighting", {"action": "restore"})
        self.assertEqual(result["status"], "no_session")
        self.assertFalse(self.events)

    async def test_delayed_app_readback_is_observed_without_a_second_launch(self):
        self.fault = "app"
        self.after = lambda: asyncio.get_running_loop().call_later(
            1.05, self.player.attributes.update, {"app_name": "Netflix"}
        )
        self.assertEqual((await self.ask(EXPLICIT))["phase"], "ready")
        self.assertEqual(self.events.count("select_source"), 1)

    async def test_across_stowed_session_untouched_dimmers_keep_original(self):
        from fixture_house import cinema

        await self.ask(EXPLICIT)
        with patch.object(cinema, "POLL", 0.01):
            self.use_start()
            result = await self.ask("Get everything ready for a movie.")
            self.assertEqual(result["phase"], "starting")
            await self.finish()
        await self.ask("Restore pre-movie lighting", {"action": "restore"})
        self.assertEqual(self.point_level(), 44)

    async def test_report_preserves_manual_audio(self):
        await self.ask(EXPLICIT)
        self.ticks = 96
        result = await self.ask(EXPLICIT)
        self.assertTrue(result["adjusted"])
        self.assertIsNone(self.bridge.movie_ack)
        self.assertEqual(result["volume"], 49)
        self.assertEqual(self.events.count("volume"), 1)

    async def test_awakens_only_a_connected_sleeping_player_once(self):
        from fixture_house import cinema

        with patch.object(cinema, "POLL", 0.01):
            self.player.state = "off"
            result = await self.ask(EXPLICIT)
            self.assertEqual(result["status"], "sent")
            self.assertEqual((await self.finish())["phase"], "ready")
        self.assertEqual(
            self.events, ["send_command", "select_source", "volume", "turn_on"]
        )
        self.assertFalse([x for x in self.log if x.startswith("view-start")])

    async def test_initial_off_signal_is_not_immediate_failure(self):
        from fixture_house import cinema

        with patch.object(cinema, "POLL", 0.02):
            self.use_start()
            self.cold = True
            await self.ask(NETFLIX)
            await asyncio.sleep(0.045)
            self.assertTrue(self.house.busy)
            self.ready()
            self.assertEqual((await self.finish())["phase"], "ready")

    async def test_no_pending_wake_on_disconnected_remote(self):
        from fixture_house import cinema

        with patch.object(cinema, "POLL", 0.03):
            self.player.state = "off"
            await self.ask(NETFLIX)
            self.remote.state = "unavailable"
            self.assertEqual((await self.finish())["status"], "unavailable")
            self.assertFalse(self.events)

    async def test_break_requires_identifiable_content(self):
        await self.ask(EXPLICIT)
        self.player.state = "playing"
        self.events.clear()
        result = await self.ask("Start intermission", {"action": "break"})
        self.assertEqual(result["status"], "unknown_content")
        self.assertFalse(self.events)
        self.assertEqual(self.point_level(), 15)

    def test_proposals_verify_all_requested_parameters(self):
        from home_tools import bind_movie

        for text, params in [
            (NETFLIX, APP),
            (EXPLICIT, dict(APP, dim=15)),
            ("I want to watch a movie. Can you set everything up?", START),
            ("Start movie night with Disney Plus.", dict(START, app="Disney+")),
            ("Start movie night with StreamCo.", dict(START, app="StreamCo")),
            (
                "Hey Jarvis, set up the room for a movie on Hulu.",
                dict(START, app="Hulu"),
            ),
            (
                "Set up movie night with Hulu and dim to twenty percent.",
                dict(START, app="Hulu", dim=20),
            ),
            ("Start movie night in the West Bedroom.", START),
            ("How about we have a movie night?", None),
            ("Start movie night if everything is ready", None),
            ("I said start movie night", None),
            ("I do not want to start movie night", None),
            ("Can you play the movie Night?", None),
            ("Do we have movie night here?", None),
            ("Set up movie night in another room", None),
            ("Turn on the Xbox and get ready for a movie", None),
        ]:
            with self.subTest(text=text):
                self.assertEqual(bind_movie(text, av.ROOM, params or START), params)
        self.assertFalse(bind_movie(EXPLICIT, av.ROOM, dict(START, dim=50)))
        self.assertFalse(bind_movie(EXPLICIT, av.ROOM, dict(START, app="YouTube")))
        self.assertFalse(bind_movie("Movie night", av.ROOM, dict(START, app="Netflix")))
        self.assertFalse(
            bind_movie(
                "Movie night with App Store", av.ROOM, dict(START, app="App Store")
            )
        )

    async def test_web_and_local_commands_never_mixed(self):
        choices = [
            proposal("movie_night", APP, "film"),
            proposal("web_lookup", {"query": "films", "kind": "search"}, "web"),
        ]
        results = await self.ask(NETFLIX, calls=choices)
        self.assertTrue(all(r["status"] == "one_command_at_a_time" for r in results))
        self.assertFalse(self.events)

    async def test_complete_parallel_proposal_maps_to_one_session(self):
        calls = [
            proposal(
                "viewing_session", {"action": "start", "source": "apple_tv"}, "screen"
            ),
            proposal("tv_volume", {"action": "movie", "room": "here"}, "sound"),
            proposal(
                "television",
                {"action": "open_app", "app": "Netflix", "room": "here"},
                "netflix",
            ),
            proposal(
                "home_control",
                {
                    "steps": [
                        {"kind": "light", "action": "set", "value": 15, "room": "here"}
                    ]
                },
                "lamps",
            ),
        ]
        result = await self.ask(EXPLICIT, calls=calls)
        self.assertTrue(all(r.get("phase") == "ready" for r in result), result)
        self.assertEqual(self.events, ["select_source", "volume", "turn_on"])
        self.assertEqual(self.bridge.sequence, 1)

    async def test_same_movie_program_no_substitutions(self):
        steps = [
            dict(kind="viewing", action="start", source="apple_tv"),
            dict(kind="television", action="open_app", app="Netflix"),
            dict(kind="tv_volume", action="movie"),
            dict(kind="light", action="set", value=15),
        ]
        for index, mutation in [
            (1, dict(app="Hulu")),
            (3, dict(value=85)),
            (3, dict(room="Other")),
            (0, dict(source="xbox")),
            (3, dict(when="playing")),
        ]:
            other = [dict(s) for s in steps]
            other[index].update(mutation)
            result = await self.ask(
                EXPLICIT, calls=[proposal("room_program", {"steps": other}, "p")]
            )
            self.assertNotIn(result[0]["status"], ("sent", "ok"))
            self.assertFalse(self.events)
        result = await self.ask(
            EXPLICIT, calls=[proposal("room_program", {"steps": steps}, "p")]
        )
        self.assertEqual(result[0].get("phase"), "ready", result)

    async def test_do_not_execute_only_the_app_or_lights_for_full_request(self):
        for name, args in [
            ("television", {"action": "open_app", "app": "Netflix", "room": "here"}),
            (
                "home_control",
                {"steps": [dict(kind="light", action="set", value=15, room="here")]},
            ),
            ("tv_volume", dict(action="movie", room="here")),
        ]:
            result = await self.ask(EXPLICIT, calls=[proposal(name, args, "x")])
            self.assertNotIn(result[0]["status"], ("sent", "ok"))
            self.assertFalse(self.events)

    def test_sanitized_review_excludes_app_title_and_raw_values(self):
        from turn_assessment import evidence

        private = "hidden_private_payload"
        d = dict(
            outcome="answered",
            user={"state": "complete", "text": "Get ready for a movie"},
            assistant=[dict(text="Setting up movie night.")],
            calls=[
                dict(
                    name="movie_night",
                    layer="adapter",
                    state="done",
                    arguments=dict(START, app=private),
                    result=dict(
                        status="sent",
                        phase="starting",
                        stage="route",
                        app=private,
                        confirmed=["start_requested", private],
                        lighting=90,
                    ),
                )
            ],
        )
        result = evidence(d)
        self.assertNotIn(private, str(result))
        self.assertIn("start_requested", str(result))
        self.assertIn("starting", str(result))

    async def test_dispatch_timeout_does_not_lose_restore(self):
        original = self.house._dispatch

        async def interrupted(*args):
            await original(*args)
            raise TimeoutError

        with patch.object(self.house, "_dispatch", interrupted):
            result = await self.ask(EXPLICIT)
        self.assertEqual(result["status"], "unconfirmed")
        self.assertEqual(self.point_level(), 15)
        self.assertEqual(self.events.count("turn_on"), 1)
        result = await self.ask("Restore pre-movie lighting", {"action": "restore"})
        self.assertEqual(result.get("phase"), "restored", result)
        self.assertEqual(self.point_level(), 44)
        self.assertEqual(self.events.count("turn_on"), 2)

    async def test_late_recovery_requires_original_ha_context(self):
        from types import SimpleNamespace as NS

        async def timed_out(*args):
            raise TimeoutError

        self.level(1, 60)
        with patch.object(self.house, "_dispatch", timed_out):
            result = await self.ask(EXPLICIT)
        self.assertEqual(result["status"], "unconfirmed")
        self.assertEqual(result["lighting"], 0)
        for i, context in enumerate(("synthetic-request", "manual")):
            self.level(i, 15)
            self.hass.states[self.points[i].eid] = NS(
                last_updated=i + 1, context=NS(id=context)
            )
        result = await self.ask("Restore pre-movie lighting", {"action": "restore"})
        self.assertEqual(result.get("phase"), "restored", result)
        self.assertEqual([self.point_level(i) for i in (0, 1)], [44, 15])
        self.assertEqual(self.events.count("turn_on"), 1)
