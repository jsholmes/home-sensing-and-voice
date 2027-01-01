"""Disconnected program-position and episode tests. Real paired wire, synthetic devices."""

import asyncio
from datetime import datetime, timedelta, timezone
import json
import unittest
from unittest.mock import patch

import home_tools
import test_viewing as av
from live_session import tool_outputs
from test_combined import proposal

BACK = {"action": "back", "seconds": 45}
FORWARD = {"action": "forward", "seconds": 75}
JUMP = {"action": "jump", "seconds": 4320}
NEXT = {"action": "next_episode"}
RESTART = {"action": "restart"}
WORDS = "Hey Jarvis, go back exactly 45 seconds."
NEVER = "Synthetic title must stay local"


def now():
    return datetime.now(timezone.utc)


class Position(unittest.IsolatedAsyncioTestCase):
    receiver = av.Session.receiver
    control = av.Session.control
    turn = av.Session.turn
    pause = av.Session.pause

    def setUp(self):
        av.Session.setUp(self)
        self.attrs = self.player.attributes
        self.attrs.update(
            media_title=NEVER,
            app_name="Stream",
            media_content_id="private-content",
            media_duration=7200,
            media_position=500,
            media_position_updated_at=now() - timedelta(seconds=2),
            supported_features=34,
        )
        self.hass.services.async_call.side_effect = self.write
        self.calls = []
        self.fail_mode = None

    def series(self):
        self.attrs.update(
            media_series_title="Private series", media_season="2", media_episode="7"
        )

    async def write(self, domain, service, data, **kwargs):
        self.calls.append((domain, service, data))
        if self.fail_mode == "lost":
            raise OSError
        if self.fail_mode == "unchanged":
            return
        if service == "media_seek":
            self.attrs.update(media_position=data["seek_position"])
        elif service == "media_next_track":
            self.attrs.update(
                media_title="New private title",
                media_content_id="private-next",
                media_episode="8",
                media_position=0,
            )
        else:
            self.fail("raw or unintended command")
        if self.fail_mode != "old":
            self.attrs["media_position_updated_at"] = now()
        if self.fail_mode == "replacement":
            self.attrs.update(media_content_id="different")
        if self.fail_mode == "wrong":
            self.attrs.update(media_position=10)
        if self.fail_mode == "other_series":
            self.attrs.update(media_series_title="Another series")

    async def ask(self, words=WORDS, args=BACK, name="tv_position", customize=None):
        tools = av.Session.tools(self, words, enable=False)
        tools.enable_viewing(startup=True)
        tools.combined = True
        tools.enable_programs(media=True)
        tools.enable_position()
        if customize:
            customize(tools)
        self.bridge = tools
        self.side = self.turn()
        ch = av.link.Channel()
        ch.reader, ch.writer = self.outgoing.reader, self.incoming
        server = asyncio.create_task(ch.serve("synthetic", self.side.call))
        try:
            results = [
                json.loads(it["output"])
                async for it in tool_outputs(
                    {}, [proposal(name, args, "pos")], tools, [], set()
                )
            ]
            self.assertEqual(len(results), 1)
            self.assertNotIn("private", str(results).lower())
            self.assertNotIn(NEVER, str(results))
            return results[0]
        finally:
            self.outgoing.close()
            await asyncio.wait_for(server, 1)

    async def test_relative_accounts_for_playback_age(self):
        result = await self.ask()
        self.assertEqual(result["status"], "ok", result)
        self.assertTrue(result["confirmed"])
        self.assertEqual(
            self.calls,
            [
                (
                    "media_player",
                    "media_seek",
                    dict(entity_id=av.PEER, seek_position=457),
                )
            ],
        )
        self.assertFalse(self.house.busy)

    async def test_jump_and_restart_keep_a_paused_player_paused(self):
        self.player.state = "paused"
        self.assertEqual(
            (await self.ask("Jump to 1 hour 12 minutes", JUMP))["status"], "ok"
        )
        self.assertEqual(self.calls[-1][2]["seek_position"], 4320)
        self.assertEqual(
            (await self.ask("Restart this movie from the beginning.", RESTART))[
                "status"
            ],
            "ok",
        )
        self.assertEqual(self.calls[-1][2]["seek_position"], 0)
        self.assertEqual(self.player.state, "paused")
        again = await self.ask("Start the movie over.", RESTART)
        self.assertTrue(again.get("already"))
        self.assertEqual(len(self.calls), 2)

    async def test_next_episode_requires_positive_identity_change(self):
        self.assertNotEqual(
            (await self.ask("Play the next episode.", NEXT))["status"], "ok"
        )
        self.assertFalse(self.calls)
        self.series()
        result = await self.ask("Play the next episode.", NEXT)
        self.assertTrue(result.get("confirmed"), result)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][1], "media_next_track")
        self.assertTrue(self.side.suppress_listening)

    async def test_never_guess_from_missing_or_old_position(self):
        for change in (
            dict(media_position_updated_at=now() - timedelta(seconds=121)),
            dict(media_position_updated_at=None),
            dict(media_position_updated_at=now() + timedelta(seconds=1)),
            dict(media_duration=0),
            dict(media_position=None),
            dict(media_position=True),
            dict(media_content_id=None, media_title=None),
            dict(supported_features=32),
            dict(supported_features=True),
            dict(media_position=10),
            dict(restored=True),
        ):
            with patch.dict(self.attrs, change):
                with self.subTest(fields=list(change)):
                    self.assertNotEqual((await self.ask())["status"], "ok")
                    self.assertFalse(self.calls)

    async def test_ambiguous_wrong_direction_wrong_target_and_partial_transcript(self):
        for words, args in [
            ("Go back 45 seconds in the other room.", BACK),
            (WORDS, {"action": "forward", "seconds": 45}),
            (WORDS, {"action": "back", "seconds": 4}),
            ("Jump to 1:12", JUMP),
            ("Don't go back 45 seconds", BACK),
            ("Skip opening credits", FORWARD),
            ("I said play the next episode", NEXT),
            ("Start over", RESTART),
            ("If you can, pause and rewind 45 seconds", BACK),
            ("Go back 45 seconds and switch to the Xbox", BACK),
            ("Turn the clock back 45 seconds", BACK),
            ("Play the next song", NEXT),
            ("Rewind 45 seconds on the kitchen TV", BACK),
        ]:
            with self.subTest(words=words):
                result = await self.ask(words, args)
                self.assertNotIn(result.get("status"), ("sent", "ok"))
        for rewrite in (
            lambda t: setattr(t, "looked_on_web", True),
            lambda t: setattr(t, "used", True),
            lambda t: t.turn.trace.data["user"].update(state="incomplete"),
        ):
            self.assertNotIn(
                (await self.ask(customize=rewrite)).get("status"), ("sent", "ok")
            )
        self.assertFalse(self.calls)

    async def test_controller_game_off_and_room_change(self):
        for status in (
            dict(av.ACTIVE, source="xbox"),
            av.OFF,
            dict(av.ACTIVE, status="busy"),
        ):
            self.status = status
            self.assertNotEqual((await self.ask())["status"], "ok")
        self.status = av.ACTIVE
        self.origin = ("other", av.SPEAKER, av.ROOM)
        self.assertNotEqual((await self.ask())["status"], "ok")
        self.assertFalse(self.calls)

    async def test_no_approximation_on_conflicting_skip(self):
        result = await self.ask(
            "Skip the opening credits",
            {"action": "skip_forward", "room": "here"},
            "television",
        )
        self.assertNotIn(result["status"], ("sent", "ok"))
        self.assertFalse(self.calls)

    async def test_changes_and_missing_supported_proof_never_retry(self):
        from fixture_house import television

        initial = self.attrs.copy()
        with patch.object(television, "READBACK", 0.02):
            for problem in ("lost", "unchanged", "wrong", "replacement", "old"):
                self.fail_mode = problem
                self.attrs.update(initial)
                self.calls.clear()
                result = await self.ask()
                with self.subTest(problem=problem):
                    self.assertEqual(result["status"], "unconfirmed", result)
                    self.assertEqual(len(self.calls), 1)
                    self.assertNotIn("confirmed", result)
                    self.assertFalse(self.house.busy)

    async def test_do_not_use_fixed_skip_to_satisfy_an_unrelated_request(self):
        for q in [
            "Skip this ad.",
            "Go to the next chapter.",
            "Jump to 1:12.",
            "Go ahead by 25 seconds.",
            "Play the next episode.",
        ]:
            result = await self.ask(q, {"action": "skip_forward"}, "television")
            self.assertNotIn(result["status"], ("sent", "ok"), q)
            self.assertFalse(self.calls)

    async def test_never_accept_stale_episode_transition(self):
        from fixture_house import television

        self.series()
        self.fail_mode = "old"
        with patch.object(television, "READBACK", 0.02):
            result = await self.ask("Play the next episode", NEXT)
            self.assertEqual(result["status"], "unconfirmed")
            self.assertEqual(len(self.calls), 1)

    def test_review_only_exports_action_and_success_evidence(self):
        from test_room_skills import record
        from turn_assessment import evidence

        item = record(text="Continue the series.")
        item.update(assistant=[{"text": "Done"}])
        item["calls"] = [
            dict(
                name="tv_position",
                layer="adapter",
                state="returned",
                arguments=dict(action="next_episode", media_title=NEVER),
                result=dict(
                    status="ok",
                    confirmed=True,
                    advanced=True,
                    media_series_title=NEVER,
                    position_seconds=1201,
                ),
            )
        ]
        safe = evidence(item)
        self.assertTrue(safe["calls"][0]["advanced"])
        self.assertEqual(safe["calls"][0]["action"], "next_episode")
        self.assertNotIn(NEVER, str(safe))
        self.assertNotIn("1201", str(safe))

    async def test_wrong_show_is_never_success(self):
        self.series()
        self.fail_mode = "other_series"
        result = await self.ask("Play the next episode", NEXT)
        self.assertEqual(result["status"], "unconfirmed", result)
        self.assertEqual(len(self.calls), 1)

    async def test_exclude_stale_episodes_and_unnumbered_tracks(self):
        self.series()
        for overrides in (
            dict(media_season=None),
            dict(media_episode=True),
            dict(media_series_title=""),
            dict(media_position_updated_at=now() - timedelta(hours=1)),
            dict(supported_features=2),
        ):
            with patch.dict(self.attrs, overrides):
                result = await self.ask("Play the next episode", NEXT)
                self.assertNotEqual(result.get("status"), "ok", list(overrides))
                self.assertFalse(self.calls)

    async def test_intflag_supported_like_home_assistant(self):
        from enum import IntFlag

        class Feature(IntFlag):
            SEEK = 2
            PAUSE = 1

        self.attrs.update(supported_features=Feature.PAUSE | Feature.SEEK)
        result = await self.ask("Fast forward one minute and fifteen seconds.", FORWARD)
        self.assertTrue(result.get("confirmed"), result)
        self.assertEqual(self.calls[-1][2]["seek_position"], 577)

    async def test_player_drift_between_observation_and_command(self):
        async def changed(*args):
            self.attrs.update(media_position=5000, media_position_updated_at=now())
            return self.status

        with patch.object(av.savant, "exchange", changed):
            result = await self.ask()
        self.assertEqual(result["status"], "changed", result)
        self.assertFalse(self.calls)

    async def test_room_locks_and_busy_source_confirmation(self):
        self.status = dict(av.ACTIVE, status="busy", observed_source="apple_tv")
        self.status.pop("source")
        with self.house.reserve([av.PEER]):
            self.assertEqual((await self.ask())["status"], "busy")
        self.assertTrue((await self.ask())["confirmed"])
        self.assertEqual(len(self.calls), 1)

    async def test_deployed_fixed_display_uses_one_local_device(self):
        from fixture_house import viewing

        self.policy.pop("viewing")
        self.policy.pop("tv_audio")
        self.policy["panel"] = viewing.Panel(av.ROOM, "pe", av.SPEAKER, av.DEVICE)
        self.status = dict(
            status="ready",
            source="apple_tv",
            service_off=False,
            tv_off=False,
            receiver_off=False,
        )
        self.assertTrue((await self.ask())["confirmed"])
        self.assertIn("panel-status", self.log)
        self.assertNotIn("view-status", self.log)

    async def test_adapter_rejects_raw_destinations_and_extra_operands(self):
        for bad in (
            dict(BACK, room="Other"),
            dict(BACK, seconds=False),
            dict(BACK, seconds=0),
            dict(BACK, seconds=1.5),
            dict(BACK, seconds=-1),
            dict(JUMP, seconds=86400),
            dict(JUMP, seconds=7200),
            dict(NEXT, seconds=2),
            dict(RESTART, source="apple_tv"),
            dict(action="skip_intro"),
            dict(action="media_seek"),
        ):
            result = await self.turn().call("tv_position", bad)
            self.assertIn(result["status"], ("invalid", "outside_program"), bad)
            self.assertFalse(self.calls)

    def test_positions_and_near_misses(self):
        for words, args in [
            ("Can you just rewind that forty-five seconds for me?", BACK),
            (
                "I missed that, can you go back 15 seconds?",
                dict(action="back", seconds=15),
            ),
            ("Play this movie from the beginning.", RESTART),
            ("Go back exactly forty-five seconds", BACK),
            ("Rewind by 45 seconds, please", BACK),
            ("Jump to 01:12:00", JUMP),
            ("Can you jump to one hour and twelve minutes?", JUMP),
            ("Go to one hour twelve minutes", JUMP),
            ("Skip ahead by 1 minute 15 seconds", FORWARD),
            ("Fast-forward the movie 75s", FORWARD),
            ("Jump ahead 75 seconds on the West Bedroom TV", FORWARD),
            ("Go back a minute on the Apple TV", dict(action="back", seconds=60)),
            ("Hey Jarvis, restart the episode", RESTART),
            ("Go back to the beginning of the film", RESTART),
            ("Go back 45 seconds in five minutes", None),
            ("Go to 01:99:00", None),
            ("Go back two minutes and then 45 seconds", None),
            ("Go back to 1:12", None),
            ("Go to episode 3", None),
            ("Restart the Apple TV", None),
            ("Restart the TV", None),
            ("Restart my Xbox", None),
            ("I wonder if we should play the next episode", None),
            ("Do not rewind by a minute", None),
            ("Rewind 1.5 minutes", None),
            ("Rewind -5 minutes", None),
            ("Skip just the ad", None),
            ("Set a timer for 45 seconds", None),
        ]:
            with self.subTest(words=words):
                self.assertEqual(home_tools.position_request(words, av.ROOM), args)

    async def test_timeline_may_jump_at_end_of_slow_service_call(self):
        from fixture_house import television

        async def slow(*a, **kw):
            await asyncio.sleep(1.55)
            await self.write(*a, **kw)

        self.hass.services.async_call.side_effect = slow
        with patch.object(television, "READBACK", 0.04):
            result = await self.ask()
        self.assertTrue(result.get("confirmed"), result)
        self.assertEqual(len(self.calls), 1)

    async def test_normal_progress_cannot_prove_short_jump(self):
        from fixture_house import television

        anchor = self.attrs["media_position_updated_at"]

        async def ignored(*a, **kw):
            self.calls.append(a)
            stamp = now()
            self.attrs.update(
                media_position=500 + (stamp - anchor).total_seconds(),
                media_position_updated_at=stamp,
            )

        self.hass.services.async_call.side_effect = ignored
        with patch.object(television, "READBACK", 0.03):
            result = await self.ask(
                "Skip ahead 1 second", {"action": "forward", "seconds": 1}
            )
        self.assertEqual(result["status"], "unconfirmed")
        self.assertEqual(len(self.calls), 1)
