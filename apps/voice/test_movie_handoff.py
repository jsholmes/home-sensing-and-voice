"""Two isolated players and a paired audio turn, without any live service calls."""

from datetime import timedelta
from types import SimpleNamespace as NS
from unittest.mock import patch
import unittest

import home_tools
import test_playback_position as player
import test_viewing as av
from fixture_house import television, video

REMOTE = "remote.studio"
TV = "media_player.studio"
ROOM = "Studio"
MOVE = {"action": "move_movie"}
WORDS = "Move this movie to the other TV and keep my place."


class Move(unittest.IsolatedAsyncioTestCase):
    turn = av.Session.turn
    pause = av.Session.pause
    receiver = av.Session.receiver
    control = av.Session.control
    series = player.Position.series
    ask = player.Position.ask

    def setUp(self):
        player.Position.setUp(self)
        self.policy["video_enabled"] = True
        self.wall = av.viewing.Panel(ROOM, "other", "assist_satellite.other", "studio")
        self.policy["panel"] = self.wall
        self.policy["apple_tvs"][ROOM] = self.wall.device
        self.attrs.update(
            media_content_type="video",
            source_list=["Netflix"],
            app_name="Netflix",
            supported_features=16391,
            media_year=1998,
        )
        self.other = NS(state="paused", attributes=dict(self.attrs, media_position=10))
        self.peer = NS(state="on", attributes={})
        self.hass.states.update({TV: self.other, REMOTE: self.peer})
        self.enterContext(
            patch.object(television, "entities", side_effect=self.entities)
        )
        self.enterContext(patch.object(av.savant, "exchange", side_effect=self.probe))
        self.signals = dict(
            status="ready",
            source="apple_tv",
            area=ROOM,
            service_off=False,
            receiver_off=False,
            tv_off=False,
        )
        self.enterContext(patch.object(video, "TITLE_INTERVAL", 0.001))
        self.blocked = False
        self.vary = lambda: None
        self.step = 0

    def entities(self, hass, device, room):
        self.assertIs(hass, self.hass)
        if (device, room) == (av.DEVICE, av.ROOM):
            return av.PEER, av.REMOTE
        self.assertEqual((device, room), (self.wall.device, ROOM))
        return TV, REMOTE

    async def probe(self, house, command, check):
        check()
        self.assertIn(command, ("panel-status", "view-status"))
        self.log.append(command)
        if command == "panel-status":
            self.step += 1
            self.vary()
            return dict(self.signals)
        return dict(self.status)

    async def write(self, domain, service, data, **kw):
        self.assertEqual(domain, "media_player")
        self.assertTrue(kw["blocking"])
        eid = data["entity_id"]
        self.assertIn(eid, (av.PEER, TV))
        self.calls.append((service, eid))
        state = self.hass.states[eid]
        if self.fail_mode == service:
            raise TimeoutError
        if service == "media_seek":
            self.assertEqual(eid, TV)
            self.assertTrue(498 <= data["seek_position"] <= 510)
            state.attributes.update(media_position=data["seek_position"])
            if self.fail_mode == "replace":
                state.attributes.update(media_content_id="different")
            if self.fail_mode == "manual":
                self.player.state = "paused"
            if self.fail_mode == "ignore":
                state.attributes.update(media_position=9)
            if self.fail_mode == "old":
                return
        elif service == "media_play":
            self.assertEqual((eid, state.state), (TV, "paused"))
            state.state = "playing"
            if self.fail_mode == "jump":
                state.attributes["media_position"] = 0
            if self.fail_mode == "switch":
                self.attrs["media_content_id"] = "private-replacement"
        elif service == "media_pause":
            self.assertEqual((eid, state.state), (av.PEER, "playing"))
            self.attrs["media_position"] = 502
            state.state = "paused"
        elif service == "play_media":
            self.assertEqual(eid, TV)
            self.assertEqual(
                data["media_content_id"], "https://www.netflix.com/title/12345678"
            )
            state.attributes = dict(self.attrs, media_position=14)
            if self.fail_mode == "page":
                return
            state.state = "playing"
            if self.fail_mode == "other":
                state.attributes["media_title"] = "Another movie"
        else:
            self.fail(service)
        state.attributes["media_position_updated_at"] = player.now()

    def link(self):
        from fixture_house import movie_handoff

        self.other.state = "idle"
        self.other.attributes = {
            "source_list": ["Netflix"],
            "supported_features": 16391,
        }
        movie_handoff.remember(
            self.house,
            av.PEER,
            dict(title=player.NEVER, year=1998, app="Netflix", path="title/12345678"),
        )

    async def move(self, words=WORDS, args=None):
        def setup(t):
            t.video = True
            t.enable_handoff()

        return await self.ask(words, MOVE if args is None else args, customize=setup)

    async def test_requires_new_peer_and_exact_words(self):
        for words in (
            "Move the lights to the other room.",
            "Don't " + WORDS,
            "If I move upstairs, " + WORDS,
            "Move this movie to the other TV and turn off the projector.",
            "Keep my place.",
            "How do I move this movie to the other TV?",
            "Move the movie to both TVs.",
            "Move my music to the other TV.",
            "Move this film to another television next time.",
        ):
            self.assertIsNone(home_tools.position_request(words, av.ROOM), words)
        self.assertNotEqual((await self.ask(WORDS, MOVE)).get("status"), "ok")
        self.assertNotEqual(
            (await self.move(args=dict(MOVE, seconds=30))).get("status"), "ok"
        )
        self.assertFalse(self.calls)
        self.assertEqual(self.log, [])

    async def test_switch_light_and_pause_still_compose(self):
        import room_program

        for words in (
            "Switch on the lights and pause the movie.",
            "Switch off the lamp and turn on the movie.",
            "Switch on movie mode.",
            "Continue the movie on this TV.",
            "Move the shades then pause my movie in here.",
            "Switch to Apple TV in the movie room.",
        ):
            self.assertFalse(home_tools.transfer_intent(words), words)
        tools = av.Session.tools(
            self, "Switch on the lights and pause the movie.", enable=False
        )
        tools.enable_viewing(startup=True)
        tools.combined = True
        tools.enable_programs(media=True)
        tools.enable_position()
        steps = [
            (
                "home_control",
                dict(steps=[dict(kind="light", room="here", action="on")]),
            ),
            ("television", dict(action="pause", room="here")),
        ]
        self.assertTrue(await room_program.compatible(tools, steps))
        tools.video = True
        tools.enable_handoff()
        self.assertTrue(await room_program.compatible(tools, steps))
        for words in (
            WORDS,
            "Don't move this film to the other screen.",
            "Switch the movie to the Studio TV.",
            "Could you transfer the film to both TVs and turn off the projector?",
            "Pick up my movie on the other TV.",
        ):
            self.assertTrue(home_tools.transfer_intent(words), words)

    async def test_target_change_during_probe_cannot_authorize_a_move(self):
        self.other.state = "playing"

        def person_paused():
            self.other.state = "paused"

        self.vary = person_paused
        self.assertNotEqual((await self.move())["status"], "ok")
        self.assertFalse(self.calls)
        self.other.state = "paused"

        def person_scrubbed():
            self.other.attributes["media_position"] = 25

        self.vary = person_scrubbed
        self.assertNotEqual((await self.move())["status"], "ok")
        self.assertFalse(self.calls)

    async def test_source_link_proof_is_created_only_after_real_title_evidence(self):
        from fixture_house import movie_handoff

        original = self.player
        original.state = "idle"
        baseline = dict(self.attrs)
        original.attributes = dict(source_list=["Netflix"], supported_features=16391)

        async def play(domain, service, args, **kw):
            self.assertEqual(service, "play_media")
            original.attributes = baseline
            original.state = "playing"

        self.hass.services.async_call.side_effect = play
        self.assertFalse(self.house.movie_links)
        args = dict(title=player.NEVER, year=1998, app="Netflix", path="title/12345678")
        result = await video.launch(self.house, av.PEER, args, None, lambda: None)
        self.assertTrue(result.get("playing"))
        self.assertIsInstance(self.house.movie_links.get(av.PEER), movie_handoff.Proven)
        self.assertEqual(len(self.house.movie_links), 1)
        old = self.house.movie_links[av.PEER]
        movie_handoff.remember(self.house, av.PEER, dict(args, path="unsupported"))
        self.assertEqual(old, self.house.movie_links[av.PEER])

    async def test_stale_title_link_and_wrong_permissions(self):
        from dataclasses import replace

        self.link()
        old = self.house.movie_links[av.PEER]
        self.house.movie_links[av.PEER] = replace(old, at=old.at - 7 * 3600)
        self.assertNotEqual((await self.move())["status"], "ok")
        self.house.movie_links[av.PEER] = old
        self.origin = ("not-authorized", *self.origin[1:])
        self.assertNotEqual((await self.move())["status"], "ok")
        self.assertFalse(self.calls)

    async def test_missing_seek_receipt_is_a_partial_outcome(self):
        from fixture_house import movie_handoff

        with patch.object(movie_handoff, "WAIT", 0.23):
            self.fail_mode = "old"
            r = await self.move()
        self.assertNotEqual(r["status"], "ok")
        self.assertTrue(r.get("dispatched"))
        self.assertFalse(r.get("destination_verified"))
        self.assertEqual(self.calls, [("media_seek", TV)])

    async def test_named_room_must_be_the_other_display(self):
        words = "Move this movie to the Studio TV and keep my place."
        for args in [MOVE, dict(MOVE, room="Kitchen"), dict(MOVE, room=av.ROOM)]:
            self.assertNotEqual((await self.move(words, args))["status"], "ok")
        self.assertNotEqual(
            (await self.move(WORDS, dict(MOVE, room=ROOM)))["status"], "ok"
        )
        self.assertFalse(self.calls)
        self.assertEqual(
            (await self.move(words, dict(MOVE, room="studio")))["status"], "ok"
        )

    async def test_recheck_after_link_before_seek(self):
        self.link()

        def swap():
            if self.step == 2:
                self.signals["source"] = "game"

        self.vary = swap
        self.assertNotEqual((await self.move())["status"], "ok")
        self.assertEqual(self.calls, [("play_media", TV)])

    async def test_destination_can_also_be_the_projection_display(self):
        self.origin = (self.wall.speaker, self.wall.satellite, self.wall.room)
        self.policy.update(
            room=ROOM, device_id=self.wall.speaker, satellite_id=self.wall.satellite
        )
        self.house.here = ROOM
        self.other.state = "playing"
        self.other.attributes["media_position"] = 500
        self.player.state = "paused"
        self.attrs.update(media_position=500, media_position_updated_at=player.now())

        async def reverse(domain, service, args, **kw):
            eid = args["entity_id"]
            self.calls.append((service, eid))
            self.hass.states[eid].state = (
                "playing" if service == "media_play" else "paused"
            )

        self.hass.services.async_call.side_effect = reverse
        got = await self.turn().call("tv_position", MOVE)
        self.assertTrue(got.get("confirmed"), got)
        self.assertEqual(self.calls, [("media_play", av.PEER), ("media_pause", TV)])

    async def test_wrong_verb_and_conditions_do_not_move(self):
        for words in (
            "Transfer this film to the other TV.",
            "Pick up my movie on the other TV.",
            "Can you continue this movie on the other Apple TV where I left off?",
        ):
            self.assertEqual(home_tools.position_request(words, av.ROOM), MOVE)
        for words in (
            "Move my film to the other room, but don't interrupt anything there.",
            "Move the movie to the other screen then turn off this TV.",
            "Turn off the other TV.",
            "Send this film to the Studio or Kitchen TV.",
        ):
            self.assertIsNone(home_tools.position_request(words, av.ROOM))
        result = await self.ask(
            WORDS, {"action": "pause", "room": "here"}, "television"
        )
        self.assertNotEqual(result["status"], "ok")
        self.assertFalse(self.calls)

    async def test_matching_paused_destination(self):
        result = await self.move()
        self.assertEqual(result["status"], "ok", result)
        self.assertTrue(result.get("confirmed"))
        self.assertTrue(result["source_paused"])
        self.assertTrue(result["destination_verified"])
        self.assertEqual(
            self.calls,
            [("media_seek", TV), ("media_play", TV), ("media_pause", av.PEER)],
        )
        self.assertFalse(self.house.busy)
        self.assertEqual(self.player.state, "paused")

    async def test_paused_source_requires_no_second_pause(self):
        self.player.state = "paused"
        self.other.attributes["media_position"] = 500
        self.assertEqual((await self.move())["status"], "ok")
        self.assertEqual(self.calls, [("media_play", TV)])

    async def test_no_seeking_away_from_an_existing_viewer(self):
        for state in ("playing", "off", "unknown", "unavailable", "standby"):
            self.other.state = state
            self.assertNotEqual((await self.move())["status"], "ok")
        self.other.state = "paused"
        for key, value in (
            ("media_year", 2002),
            ("media_duration", 7190),
            ("app_name", "Other"),
            ("media_content_id", "other"),
            ("media_title", "Other"),
            ("media_content_id", None),
            ("supported_features", 0),
            ("media_episode", 1),
        ):
            saved = self.other.attributes.copy()
            self.other.attributes[key] = value
            self.assertNotEqual((await self.move())["status"], "ok", (key, value))
            self.other.attributes = saved
        self.assertFalse(self.calls)

    async def test_no_motion_when_one_room_is_off(self):
        self.signals.update(status="off", tv_off=True)
        result = await self.move()
        self.assertNotEqual(result.get("status"), "ok")
        self.assertFalse(self.calls)
        self.assertEqual(self.player.state, "playing")
        self.assertTrue(500 <= result.get("place_seconds", 0) <= 510)

    async def test_one_link_to_idle_display(self):
        self.link()
        result = await self.move()
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(
            self.calls,
            [("play_media", TV), ("media_seek", TV), ("media_pause", av.PEER)],
        )
        self.assertNotIn("12345678", str(result))

    async def test_never_link_from_untrusted_metadata(self):
        self.other.state = "idle"
        self.attrs["media_content_id"] = "https://www.netflix.com/title/12345678"
        self.assertNotEqual((await self.move())["status"], "ok")
        self.assertFalse(self.calls)

    async def test_details_page_does_not_stop_original(self):
        self.link()
        self.fail_mode = "page"
        result = await self.move()
        self.assertNotEqual(result["status"], "ok")
        self.assertFalse(result.get("source_paused"))
        self.assertEqual(self.calls, [("play_media", TV)])
        self.assertEqual(self.player.state, "playing")

    async def test_manual_change_or_failed_seek_keeps_original(self):
        for fault in (
            "media_seek",
            "media_play",
            "switch",
            "replace",
            "manual",
            "jump",
        ):
            self.fail_mode = fault
            self.calls.clear()
            self.player.state = "playing"
            self.attrs.update(
                media_content_id="private-content",
                media_position_updated_at=player.now(),
            )
            self.other.state = "paused"
            self.other.attributes = dict(self.attrs, media_position=10)
            result = await self.move()
            self.assertNotEqual(result["status"], "ok", (fault, result))
            self.assertNotIn(("media_pause", av.PEER), self.calls)
            self.assertEqual(self.calls.count(("media_seek", TV)), 1)
            self.assertFalse(self.house.busy)

    async def test_unconfirmed_pause_never_retries(self):
        self.fail_mode = "media_pause"
        result = await self.move()
        self.assertTrue(result.get("destination_verified"), result)
        self.assertFalse(result.get("source_paused"))
        self.assertNotEqual(result["status"], "ok")
        self.assertEqual(self.calls.count(("media_pause", av.PEER)), 1)

    async def test_no_content_identifier_or_timeline(self):
        for key, val in (
            ("media_position_updated_at", player.now() - timedelta(minutes=4)),
            ("media_content_id", None),
            ("media_position", float("nan")),
            ("media_title", None),
            ("media_series_title", "Not a movie"),
            ("media_content_type", "music"),
        ):
            saved = self.attrs.copy()
            self.attrs[key] = val
            self.assertNotEqual((await self.move())["status"], "ok", (key, val))
            self.attrs.update(saved)
            if key not in saved:
                self.attrs.pop(key)
        self.assertFalse(self.calls)

    async def test_room_switch_must_block_source_pause(self):
        def switch():
            if self.step > 1:
                self.signals["source"] = "xbox"

        self.vary = switch
        r = await self.move()
        self.assertNotEqual(r["status"], "ok")
        self.assertNotIn(("media_pause", av.PEER), self.calls)

    async def test_content_binding_and_scope(self):
        self.link()
        self.attrs["media_content_id"] = "other"
        self.assertNotEqual((await self.move())["status"], "ok")
        self.attrs["media_content_id"] = "private-content"
        self.policy["apple_tvs"]["Third"] = "ambiguous"
        self.assertNotEqual((await self.move())["status"], "ok")
        del self.policy["apple_tvs"]["Third"]
        self.policy["video_enabled"] = False
        self.assertNotEqual((await self.move())["status"], "ok")
        self.assertFalse(self.calls)

    async def test_target_locks_and_missing_receiver(self):
        for entity in (
            TV,
            REMOTE,
            av.PEER,
            av.REMOTE,
            "viewing:" + ROOM,
            "viewing:" + av.ROOM,
            "receiver:" + av.CONFIG.mac,
        ):
            with self.house.reserve([entity]):
                self.assertNotEqual((await self.move())["status"], "ok", entity)
        self.source = "G2"
        self.assertNotEqual((await self.move())["status"], "ok")
        self.assertFalse(self.calls)
