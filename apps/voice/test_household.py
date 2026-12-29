"""Pure policy fixtures. No HA import, speakers, sensor values or credentials."""

import asyncio
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

sys.path.insert(
    0, str(Path(__file__).parent / "home_assistant/custom_components/jarvis_input")
)
from household import Household, light_status, speech_gate


def snapshot(label="Zone A", state="idle", group=None, **kwargs):
    key = "media_player.example"
    return {
        key: (
            label,
            NS(
                state=state,
                attributes=dict(
                    group_members=[key] if group is None else group,
                    volume_level=0.15,
                    is_volume_muted=False,
                    **kwargs,
                ),
            ),
        )
    }


class PolicyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.speakers = snapshot()
        self.lights = [
            ("Zone A", "A1", "on"),
            ("Zone A", "A2", "off"),
            ("Zone B", "B1", "unknown"),
        ]
        self.action = AsyncMock()
        self.api = Household(
            "Zone A",
            lambda: self.lights,
            lambda: self.speakers,
            self.action,
            allow_playback=True,
        )

    def test_light_projections(self):
        result = light_status(self.lights, "all", "Zone A")
        self.assertEqual(result["on"], 1)
        self.assertEqual(result["unknown"], 1)
        self.assertNotIn("A1", str(result))
        room = light_status(self.lights, "here", "Zone A")
        self.assertEqual(room["on"], ["A1"])
        self.assertNotIn("B1", str(room))
        self.assertEqual(
            light_status(self.lights, "Zone", "Zone A")["status"], "unknown_room"
        )

    async def test_one_action_per_turn(self):
        self.speakers = snapshot(state="playing")
        result = await self.api.call("music", {"action": "pause"})
        self.action.assert_awaited_once_with("media_player.example", "media_pause", {})
        self.assertEqual(result["status"], "sent")
        self.assertEqual(
            (await self.api.call("music", {"action": "play"}))["status"], "already_sent"
        )

    async def test_group_and_unknown_target(self):
        self.speakers = snapshot(
            state="playing", group=["media_player.example", "media_player.b"]
        )
        for args in [
            {"action": "pause"},
            {"action": "pause", "room": "Zone X"},
            {"action": "pause", "room": "all"},
            {"action": "turn_on"},
            {"action": "play", "entity_id": "media_player.other"},
        ]:
            self.assertNotIn(
                (await self.api.call("music", args))["status"], ["ok", "sent"]
            )
        self.action.assert_not_awaited()

    async def test_no_utterance(self):
        async def frames():
            for _ in range(260):
                yield b"\0" * 640

        self.assertEqual([x async for x in speech_gate(frames(), lambda: False)], [])

    async def test_pre_roll(self):
        spoken = False

        async def frames():
            nonlocal spoken
            for _ in range(100):
                yield b"\0" * 640
            spoken = True
            yield b"hi" * 320

        out = [x async for x in speech_gate(frames(), lambda: spoken)]
        self.assertEqual(out[-1], b"hi" * 320)
        self.assertTrue(2 < len(out) < 50)

    async def test_no_light_mutation_and_readonly_by_default(self):
        api = Household(
            "Zone A", lambda: self.lights, lambda: self.speakers, self.action
        )
        self.assertEqual(
            (await api.call("music", {"action": "pause"}))["status"], "read_only"
        )
        self.assertEqual(
            (await api.call("light_status", {"action": "toggle"}))["status"],
            "unsupported",
        )
        self.action.assert_not_awaited()

    async def test_pause_resume_fallback_and_volume(self):
        self.speakers = snapshot(state="paused")
        self.action.return_value = True
        result = await self.api.call("music", {"action": "play"})
        self.action.assert_awaited_once_with("media_player.example", "media_play", {})
        self.assertEqual(result["action"], "resume")
        self.assertTrue(self.api.suppress_listening)
        self.action.reset_mock()
        self.speakers = snapshot()
        api = Household(
            "Zone A",
            lambda: [],
            lambda: self.speakers,
            self.action,
            allow_playback=True,
            stations={"Fixture Mix": "https://example.org/audio"},
            fallback="Fixture Mix",
        )
        self.speakers["media_player.example"][1].attributes["volume_level"] = 0.95
        self.assertEqual(
            (await api.call("music", {"action": "play"}))["status"], "check_volume"
        )
        self.action.assert_not_awaited()
        self.speakers = snapshot()
        self.action.return_value = True
        self.assertEqual((await api.call("music", {"action": "play"}))["status"], "ok")
        self.action.assert_awaited_once_with(
            "media_player.example",
            "play_media",
            {
                "media_content_id": "https://example.org/audio",
                "media_content_type": "music",
            },
        )

    async def test_rejected_playback_allows_followup_without_retry(self):
        self.speakers = snapshot(state="paused")
        self.action.side_effect = RuntimeError("synthetic rejection")
        with self.assertRaises(RuntimeError):
            await self.api.call("music", {"action": "resume"})
        self.assertFalse(self.api.suppress_listening)
        result = await self.api.call("music", {"action": "resume"})
        self.assertEqual(result["status"], "already_sent")
        self.action.assert_awaited_once()

    async def test_quiet_after_dispatch_can_follow_up_until_music_starts(self):
        self.speakers = snapshot(state="paused")
        self.action.return_value = False
        result = await self.api.call("music", {"action": "play"})
        self.assertEqual(result["status"], "sent")
        self.assertFalse(self.api.suppress_listening)
        for state in ("buffering", "playing", "unavailable", "unknown"):
            self.speakers = snapshot(state=state)
            self.assertTrue(self.api.suppress_listening, state)
        self.speakers = {}
        self.assertTrue(self.api.suppress_listening)
        self.action.assert_awaited_once()

    async def test_playback_cancellation_does_not_latch_a_quiet_speaker(self):
        self.action.side_effect = asyncio.CancelledError
        self.speakers = snapshot(state="paused")
        with self.assertRaises(asyncio.CancelledError):
            await self.api.call("music", {"action": "play"})
        self.assertFalse(self.api.suppress_listening)
        self.speakers = snapshot(state="playing")
        self.assertTrue(self.api.suppress_listening)

    async def test_listening_blocked_while_request_pending_and_after_success(self):
        self.speakers = snapshot(state="paused")

        async def dispatch(*_):
            self.assertTrue(self.api.suppress_listening)
            return True

        self.action.side_effect = dispatch
        await self.api.call("music", {"action": "resume"})
        self.assertTrue(self.api.suppress_listening)

    async def test_no_raw_stream_and_no_queue_clear(self):
        for payload in (
            {"station": "https://example.net/sound"},
            {"spotify": "https://example.net/sound"},
            {"spotify": "track/" + "a" * 22 + "?redirect=bad"},
        ):
            self.assertEqual(
                (await self.api.call("music", {"action": "play", **payload}))["status"],
                "not_found",
            )
        self.action.assert_not_awaited()
        await self.api.call("music", {"action": "play", "spotify": "track/" + "a" * 22})
        self.assertEqual(self.action.await_args.args[2]["enqueue"], "play")

    async def test_unknown_and_empty(self):
        self.assertEqual(
            (await self.api.call("music", {"action": "resume"}))["status"], "empty"
        )
        self.assertEqual(
            (await self.api.call("music", {"action": "play"}))["status"], "empty"
        )
        self.assertEqual(
            (await self.api.call("music", {"action": "pause", "room": "other"}))[
                "status"
            ],
            "unknown_room",
        )
        self.action.assert_not_awaited()
