"""Rolling dialogue over a synthetic paired channel. No external service."""

import asyncio
import time
import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock, patch

import test_live
import test_paired_tools as paired
from diagnostics import Dialog
from live import LiveBridge
from live_session import RealtimeSession, generate
from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.event import Event
from wyoming.handle import Handled


def verdict(word="KEEP", *, status="completed", tag="followup_gate"):
    return dict(
        type="response.done",
        response=dict(
            metadata={"kind": tag},
            status=status,
            output=[
                dict(
                    type="message",
                    role="assistant",
                    status="completed",
                    content=[dict(type="output_text", text=word)],
                )
            ],
        ),
    )


class Rolling(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = test_live.LiveTests.asyncSetUp
    client = test_live.LiveTests.client
    read = test_live.LiveTests.read
    play = test_live.LiveTests.play
    enable = paired.ChannelTests.enable

    def begin(self):
        self.cfg, self.tls = self.enable()
        self.bridge.cfg.update(rolling_followups=True, defer_playback=True)
        self.dispatch = AsyncMock(return_value={"status": "ok"})

    async def request(self, depth, decision=None, arm=True, tool=None):
        ch = paired.Channel()
        await ch.open(self.cfg, self.tls)
        self.addCleanup(ch.close)
        ctx = dict(test_live.CTX, depth=depth, can_listen=True, rolling_followups=True)
        if tool == "play":
            ctx["playback"] = True
        for item in (
            Transcribe(context=ctx),
            AudioStart(16000, 2, 1),
            AudioChunk(16000, 2, 1, test_live.PCM),
            AudioStop(),
        ):
            await ch.write(item.event())
        receipt = Transcript.from_event(await ch.read())
        self.assertIs(receipt.context.get("rolling_followups"), True)
        self.assertFalse(receipt.context["listen_again"])
        pending = Mock(side_effect=arm) if callable(arm) else Mock(return_value=arm)
        worker = asyncio.create_task(ch.serve(receipt.text, self.dispatch, pending))
        async with self.client() as c:
            await c.write_event(Transcript(receipt.text, context=test_live.CTX).event())
            peer = self.peers[-1]
            await asyncio.wait_for(peer.answer.wait(), 1)
            peer.answer.clear()
            if depth:
                gate = peer.sent[-1]["response"]
                self.assertEqual(gate["conversation"], "none")
                self.assertEqual(gate["tools"], [])
                self.assertEqual(gate["tool_choice"], "none")
                self.assertEqual(gate["output_modalities"], ["text"])
                peer.queue.put_nowait(verdict(decision))
            if not depth or decision == "KEEP":
                if tool:
                    peer.done([paired.call("music", args={"action": tool})])
                peer.delta()
                peer.done()
            reply = Handled.from_event(await c.read_event())
        if reply.text:
            self.assertEqual(await self.read(reply.text), test_live.PCM)
        peer.answer.clear()
        await asyncio.wait_for(worker, 1)
        return reply, pending

    async def test_rearm_after_third_answer_and_stop_on_side_talk(self):
        self.begin()
        for depth in [0, 1, 2, 2, 2]:
            reply, pending = await self.request(
                depth, "KEEP", tool="status" if depth == 1 else None
            )
            self.assertTrue(reply.continue_conversation)
            pending.assert_called_once_with()
        self.assertEqual(len(self.peers), 1)
        self.dispatch.assert_awaited_once()
        reply, pending = await self.request(2, "STOP")
        self.assertFalse(reply.text)
        self.assertFalse(reply.continue_conversation)
        pending.assert_not_called()
        self.assertIsNone(self.bridge.current)
        self.assertIsNone(self.bridge.provider.socket)
        self.dispatch.assert_awaited_once()
        self.assertIn("ignored_followup", self.log.getvalue())

    async def test_no_speech_requires_pair_but_never_calls_the_provider(self):
        self.begin()
        gate = Mock(failed=False)
        gate.feed.return_value = gate.finish.return_value = False
        self.bridge.speech_gate = Mock(return_value=gate)
        # A wake is unaffected. Silence must leave its warm session intact.
        await self.request(0)
        self.bridge.speech_gate.assert_not_called()
        peer = self.peers[0]
        sent = list(peer.sent)
        self.bridge.dialog = Mock()
        self.bridge.journal = Mock(record_audio=True, close=AsyncMock())
        self.bridge.cfg.update(retry_transcription=True)
        ch = paired.Channel()
        await ch.open(self.cfg, self.tls)
        self.addCleanup(ch.close)
        ctx = dict(test_live.CTX, depth=1, can_listen=True, rolling_followups=True)
        for item in (
            Transcribe(context=ctx),
            AudioStart(16000, 2, 1),
            AudioChunk(16000, 2, 1, bytes(6400)),
            AudioStop(),
        ):
            await ch.write(item.event())
        receipt = Transcript.from_event(await ch.read())
        self.assertTrue(receipt.text)
        self.assertFalse(receipt.context["listen_again"])
        turn = self.bridge.current
        self.assertIsNone(turn.worker)
        self.assertFalse(turn.backup)
        self.assertIsNone(turn.capture)
        self.assertTrue(turn.incoming.empty())
        async with self.client() as c:
            await c.write_event(Transcript(receipt.text, context=test_live.CTX).event())
            reply = Handled.from_event(await c.read_event())
        self.assertFalse(reply.text)
        self.assertFalse(reply.continue_conversation)
        self.assertIsNone(self.bridge.current)
        self.assertEqual(peer.sent, sent)
        self.assertEqual(len(self.bridge.calls), 1)
        self.bridge.dialog.add.assert_not_called()
        self.bridge.journal.audio.assert_not_called()
        self.dispatch.assert_not_awaited()
        self.assertIn("no_speech", self.log.getvalue())
        self.assertIn("ignored_followup", self.log.getvalue())
        self.bridge.journal = self.bridge.dialog = None
        gate.finish.return_value = True
        reply, arm = await self.request(1, "KEEP")
        arm.assert_called_once_with()
        self.assertTrue(reply.text)
        self.assertEqual(len(self.peers), 1)

    async def test_followup_speech_still_needs_relevance(self):
        self.begin()
        gate = Mock(failed=False)
        gate.feed.return_value = True
        self.bridge.speech_gate = Mock(return_value=gate)
        reply, arm = await self.request(2, "STOP")
        self.assertFalse(reply.text)
        arm.assert_not_called()
        gate.feed.assert_called_once_with(test_live.PCM)
        gate.finish.assert_not_called()
        self.assertIn("speech_detected", self.log.getvalue())

    async def test_rejected_music_and_successful_followup_over_paired_link(self):
        from household import Household, UnsupportedMedia

        from test_household import snapshot

        self.begin()
        act = AsyncMock(side_effect=[UnsupportedMedia(), True])
        for depth in (0, 1):
            api = Household(
                "Zone A",
                list,
                snapshot,
                act,
                stations={"Mix": "x-rincon-mp3radio://example.org/mix"},
                fallback="Mix",
                allow_playback=True,
            )
            self.dispatch = AsyncMock(side_effect=api.call)
            reply, pending = await self.request(
                depth,
                "KEEP",
                arm=lambda turn=api: not turn.suppress_listening,
                tool="play",
            )
            self.dispatch.assert_awaited_once_with("music", {"action": "play"})
            pending.assert_called_once_with()
            self.assertIs(reply.continue_conversation, depth == 0)
            self.assertEqual(act.await_count, depth + 1)
        self.assertEqual(len(self.peers), 1)

    async def test_suppress_when_music_or_last_turn_of_budget(self):
        self.begin()
        result, called = await self.request(0, arm=False)
        self.assertTrue(result.text)
        called.assert_called_once_with()
        self.assertFalse(result.continue_conversation)
        self.bridge.calls = [time.monotonic()] * 29
        result, called = await self.request(0)
        self.assertFalse(result.continue_conversation)
        called.assert_not_called()
        self.assertEqual(len(self.bridge.calls), 30)

    async def test_old_adapter_stays_bounded(self):
        cfg, tls = self.enable()
        self.bridge.cfg.update(rolling_followups=True, defer_playback=True)
        ch = paired.Channel()
        await ch.open(cfg, tls)
        self.addCleanup(ch.close)
        for item in (
            Transcribe(context=dict(test_live.CTX, depth=2, can_listen=True)),
            AudioStart(16000, 2, 1),
            AudioChunk(16000, 2, 1, test_live.PCM),
            AudioStop(),
        ):
            await ch.write(item.event())
        receipt = Transcript.from_event(await ch.read())
        self.assertFalse(receipt.context["listen_again"])
        self.assertFalse(receipt.context.get("rolling_followups"))


class Decisions(unittest.IsolatedAsyncioTestCase):
    async def test_arming_cannot_expand_the_tool_budget_or_replay(self):
        listen = Event(type="paired-listen", data={"turn": "receipt"})
        calls = [
            Event(
                type="paired-call",
                data={
                    "turn": "receipt",
                    "seq": i,
                    "name": "music",
                    "args": {"action": "status"},
                },
            )
            for i in range(1, 7)
        ]
        for messages, expected, arms in (
            ([listen, listen, *calls], 0, 1),
            ([*calls, listen], 5, 0),
            ([*calls[:5], listen, *calls[5:]], 5, 1),
            ([Event(type="paired-listen", data={"turn": "wrong"})], 0, 0),
            (
                [Event(type="paired-listen", data={"turn": "receipt"}, payload=b"x")],
                0,
                0,
            ),
        ):
            ch = paired.Channel()
            ch.read = AsyncMock(side_effect=[*messages, None])
            ch.write = AsyncMock()
            arm = Mock(return_value=True)
            dispatch = AsyncMock(return_value={"status": "ok"})
            await ch.serve("receipt", dispatch, arm)
            self.assertEqual(dispatch.await_count, expected)
            self.assertEqual(arm.call_count, arms)

    async def test_followup_timeout_and_partial_input_do_not_restore(self):
        peer = test_live.Provider()
        peer.recv = AsyncMock(side_effect=TimeoutError)
        emit = AsyncMock()
        self.assertFalse(
            await generate(peer, {}, emit, lambda _: None, screen_followup=True)
        )
        emit.assert_not_awaited()
        dialog = Dialog(600, None, True)
        self.addCleanup(dialog.reset)
        row = dialog.add(1, time.monotonic(), "fake", "fake", True)
        row.data["followup_decision"] = "pending"
        row.input("Unverified side conversation", "complete")
        row.finish("interrupted", None, {}, False)
        self.assertIsNone(
            await dialog.background(dialog.add(2, time.monotonic(), "fake", "fake"))
        )

    async def test_no_unrelated_input_in_restored_session(self):
        dialog = Dialog(600, None, True)
        self.addCleanup(dialog.reset)

        def add(n):
            return dialog.add(n, time.monotonic(), "fake", "fake")

        for i, text, outcome in [
            (1, "Bring up the gallery", "answer_written"),
            (2, "Overheard fragment", "ignored_followup"),
        ]:
            row = add(i)
            row.input(text, "complete")
            row.finish(outcome, None, {}, False)
        restored = await dialog.background(add(3))
        self.assertIn("gallery", restored)
        self.assertNotIn("Overheard", restored)

    async def test_only_completed_matching_keep_can_reach_tools(self):
        for invalid in (
            verdict("STOP"),
            verdict("KEEP."),
            verdict(tag="other"),
            verdict(status="incomplete"),
            verdict(""),
            {
                "type": "response.done",
                "response": {
                    "metadata": {"kind": "followup_gate"},
                    "status": "completed",
                    "output": [paired.call("music", args={"action": "pause"})],
                },
            },
        ):
            peer = test_live.Provider()
            peer.queue.put_nowait(invalid)
            emit = AsyncMock()
            tools = Mock(native=False, specs=[], invoke=AsyncMock())
            async with asyncio.timeout(1):
                result = await generate(
                    peer, {}, emit, lambda _: None, tools=tools, screen_followup=True
                )
            self.assertIs(result, False)
            emit.assert_not_awaited()
            tools.invoke.assert_not_awaited()
            self.assertEqual(
                [e["type"] for e in peer.sent],
                ["input_audio_buffer.commit", "response.create"],
            )

    async def test_voice_consistent_during_transcription_and_reuse(self):
        opts = []

        @asynccontextmanager
        async def connect(key, *, live_options):
            opts.append(live_options)
            yield test_live.Provider()

        with patch("live_session.session", connect):
            for transcribe in (False, True):
                client = RealtimeSession(
                    "unused",
                    transcribe=transcribe,
                    voice="ballad",
                    voice_style="british",
                )
                self.addAsyncCleanup(client.close)
                await client.borrow()
                client.release()
                _, reused = await client.borrow()
                self.assertTrue(reused)
                self.assertEqual(opts[-1]["audio"]["output"]["voice"], "ballad")
                self.assertIn("Received Pronunciation", opts[-1]["instructions"])
                self.assertIn("non-rhotic", opts[-1]["instructions"])
                self.assertEqual(
                    "transcription" in opts[-1]["audio"]["input"], transcribe
                )
        peer = test_live.Provider()
        peer.delta()
        peer.done()
        await generate(
            peer,
            {},
            AsyncMock(),
            lambda _: None,
            approved=("Demo",),
            voice_style="british",
        )
        self.assertIn(
            "Received Pronunciation", peer.sent[-1]["response"]["instructions"]
        )
        self.assertIn("non-rhotic", peer.sent[-1]["response"]["instructions"])
        self.assertNotIn(
            "light British cadence", peer.sent[-1]["response"]["instructions"]
        )

    def test_advertise_selected_voice_without_changing_other_bridges(self):
        cfg = dict(ha="127.0.0.1", device="demo", satellite="demo")
        british = LiveBridge(dict(cfg, voice="cedar", voice_style="british"), "unused")
        self.assertEqual(british.info.tts[0].voices[0].name, "cedar")
        self.assertEqual(british.info.tts[0].voices[0].description, "Cedar")
        self.assertEqual(british.info.tts[0].name, "Jarvis Voice")
        selected = LiveBridge(
            dict(cfg, voice="ballad", voice_style="british"), "unused"
        )
        self.assertEqual(selected.info.tts[0].voices[0].description, "Ballad")
        self.assertEqual(selected.provider.voice, "ballad")
        self.assertEqual(LiveBridge(cfg, "unused").info.tts[0].voices[0].name, "marin")
        for bad in ({"voice": "bogus"}, {"voice_style": "arbitrary prompt"}):
            with self.assertRaises(ValueError):
                LiveBridge(dict(cfg, **bad), "unused")
