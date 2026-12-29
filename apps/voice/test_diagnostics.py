"""No real provider, microphone, credentials or devices."""

import asyncio
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import test_live
from diagnostics import Dialog, Journal, Record, complete_input, files, private_root
from live_session import ASR, CaptionWire, tool_outputs
from music_catalog import Catalog
from test_paired_tools import call
from wyoming.asr import Transcript
from wyoming.audio import AudioChunk, AudioStop
from wyoming.handle import Handled


def record(journal=None, seq=1):
    return Record(journal, seq, "demo", time.monotonic(), "mock", ASR)


def input_events(peer, tag, words):
    peer.queue.put_nowait(dict(type="input_audio_buffer.committed", item_id=tag))
    peer.queue.put_nowait(
        dict(
            type="conversation.item.input_audio_transcription.completed",
            item_id=tag,
            transcript=words,
        )
    )


def answer(peer, tag, text):
    peer.queue.put_nowait(
        dict(type="response.output_audio_transcript.delta", item_id=tag, delta=text[:5])
    )
    peer.delta()
    peer.queue.put_nowait(
        dict(type="response.output_audio_transcript.done", item_id=tag, transcript=text)
    )
    peer.done(
        [
            dict(
                type="message",
                id=tag,
                content=[{"type": "output_audio", "transcript": text}],
            )
        ]
    )


class Journaling(unittest.IsolatedAsyncioTestCase):
    def folder(self):
        return Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    async def test_owner_only_rollover_scrubbing_and_complete_calls(self):
        folder = self.folder()
        self.assertEqual(list(folder.iterdir()), [])
        foreign = folder / "keep.json"
        foreign.write_text("sentinel")
        old = folder / f"turn-{int((time.time() - 90_000) * 1e6)}-1234567890abcdef.json"
        old.write_text("{}")
        j = Journal(folder)
        self.assertFalse(old.exists())
        a = record(j)
        a.input("synthetic question", "complete")
        a.note(
            dict(
                type="response.output_audio_transcript.delta",
                item_id="out",
                delta="Hello",
            )
        )
        a.note(
            dict(
                type="response.output_audio_transcript.done",
                item_id="out",
                transcript="Hello there",
            )
        )
        entry = call("home_status", "tag", dict(topic="light", room="Here"))
        a.note(
            dict(
                type="response.done", response=dict(status="completed", output=[entry])
            )
        )
        reply = {
            "status": "ok",
            "secret": "do_not_print",
            "access_token": "super-secret",
            "states": list(range(250)),
            "description": "Bearer do_not_print",
            "specific": "sk-test" + "0" * 18,
        }
        tools = AsyncMock()
        tools.invoke.return_value = reply
        out = [i async for i in tool_outputs({}, [entry], tools, (), set(), a)]
        self.assertEqual(json.loads(out[0]["output"]), reply)
        a.finish("answer_written", None, {}, False)
        await j.close()
        (f,) = list(files(folder))
        self.assertEqual(f.stat().st_mode & 0o777, 0o600)
        raw = f.read_text()
        d = json.loads(raw)
        self.assertEqual(d["calls"][0]["result"]["states"][-1], 249)
        self.assertEqual(d["calls"][0]["arguments"]["topic"], "light")
        self.assertEqual(d["assistant"][0]["text"], "Hello there")
        self.assertEqual(d["user"]["text"], "synthetic question")
        for secret in ("super-secret", "do_not_print", "sk-test", "audio.delta"):
            self.assertNotIn(secret, raw)
        with patch("diagnostics.time.time", return_value=time.time() + 86500):
            self.assertEqual(list(files(folder)), [])
            self.assertEqual(list(files(folder, sweep=True)), [])
        self.assertFalse(f.exists())
        self.assertTrue(foreign.exists())

    def test_private_directory(self):
        p = self.folder()
        alias = p / "alias"
        alias.symlink_to(p, target_is_directory=True)
        with self.assertRaises(ValueError):
            private_root(alias)
        with self.assertRaises(ValueError):
            private_root("relative")
        public = p / "public"
        public.mkdir()
        os.chmod(public, 0o755)
        with self.assertRaises(PermissionError):
            Journal(public)

    async def test_late_asr_is_attributed_even_during_new_turn(self):
        peer = test_live.Provider()
        socket = CaptionWire(peer)
        self.addAsyncCleanup(socket.close)
        a, b = record(), record(seq=2)
        socket.commits.extend([a, b])
        for tag in ["old", "new"]:
            peer.queue.put_nowait(
                dict(type="input_audio_buffer.committed", item_id=tag)
            )
        a.finish("answer_written", None, {}, False)
        for tag in ["new", "unknown", "old"]:
            peer.queue.put_nowait(
                dict(
                    type="conversation.item.input_audio_transcription.completed",
                    item_id=tag,
                    transcript="words " + tag,
                )
            )
        await asyncio.wait_for(a.user_ready.wait(), 1)
        self.assertEqual(a.data["user"]["text"], "words old")
        self.assertEqual(b.data["user"]["text"], "words new")
        self.assertFalse(socket.items)

    async def test_lost_asr_is_retried_once_but_never_replayed(self):
        a = record()
        a.input("", "failed")
        pcm = bytearray(b"example audio")
        with patch(
            "diagnostics.transcribe_once", return_value="retry sentence"
        ) as retry:
            await complete_input(a, "fake", pcm)
            await complete_input(a, "fake", bytearray(b"more"))
        self.assertEqual(retry.call_count, 1)
        self.assertFalse(pcm)
        self.assertEqual(a.data["user"]["text"], "retry sentence")
        self.assertFalse(a.data["calls"])
        a = record()
        a.input("", "missing")
        with patch(
            "diagnostics.transcribe_once", side_effect=TimeoutError("sensitive")
        ):
            await complete_input(a, "unused", bytearray(b"a"))
        self.assertEqual(a.data["user"]["state"], "failed")
        self.assertNotIn("sensitive", str(a.data))

    async def test_reconnection_limited_to_short_dialog_no_effects(self):
        d = Dialog(0.06, None, True)
        old = d.add(1, time.monotonic(), "m", ASR)
        old.input("turn on a light", "complete")
        old.begin("home_control", {"never_replay": 1}, "adapter")
        old.output(("msg", 0), "Done", False)
        old.finish("interrupted", None, {}, False)
        cur = d.add(2, time.monotonic(), "m", ASR)
        data = await d.background(cur)
        self.assertIn("uncertain", data)
        self.assertNotIn("never_replay", data)
        self.assertNotIn("Done", data)
        await asyncio.sleep(0.1)
        self.assertIsNone(await d.background(cur))
        self.assertFalse(d.recent)
        self.assertNotEqual(d.id, old.data["session"])

    async def test_broken_storage_never_prevents_answer(self):
        j = Journal(self.folder())
        with (
            patch.object(j, "write", side_effect=OSError),
            patch("builtins.print") as warning,
        ):
            r = record(j)
            r.input("not for stdout", "complete")
            await j.close()
            self.assertIn("unavailable", str(warning.call_args))
            self.assertNotIn("not for stdout", str(warning.call_args))

    async def test_interrupted_song_uses_title_without_payload(self):
        d = Dialog(30, None, True)
        old = d.add(1, time.monotonic(), "m", ASR)
        old.input("Blue and Green", "complete")
        call_record = old.begin(
            "catalog.find", {"query": "Blue in Green jazz", "kind": "track"}, "catalog"
        )
        old.end(call_record, {"title": "Blue in Green", "spotify": "hidden_URI"})
        old.finish("interrupted", None, {}, False)
        cur = d.add(2, time.monotonic(), "m", ASR)
        data = await d.background(cur)
        self.assertEqual(json.loads(data)[0]["verified_title"], "Blue in Green")
        self.assertNotIn("hidden_URI", data)
        self.assertNotIn("catalog.find", data)
        d.reset()

    async def test_web_lookup_and_cache_observable(self):
        catalog = Catalog("unused", "test")
        trace = record()
        item = "track/" + "a" * 22
        url = "https://open.spotify.com/" + item
        selection = {
            "status": "completed",
            "output": [
                {"type": "message", "content": [{"text": url}]},
                {"type": "web_search_call", "action": {"sources": [{"url": url}]}},
            ],
        }
        with (
            patch("music_catalog.fetch", return_value=selection) as fetch,
            patch("music_catalog.verify", return_value=(item, "Synthetic title")),
        ):
            for _ in range(2):
                self.assertEqual(
                    await catalog.find("synthetic", "track", trace=trace),
                    (item, "Synthetic title"),
                )
            self.assertEqual(fetch.call_count, 1)
        self.assertEqual(
            [c["name"] for c in trace.data["calls"]], ["web_search", "spotify.oembed"]
        )
        self.assertEqual(trace.data["events"][-1]["event"], "catalog_cache_hit")


class Interruptions(unittest.IsolatedAsyncioTestCase):
    client = test_live.LiveTests.client
    read = test_live.LiveTests.read
    capture = test_live.LiveTests.capture
    play = test_live.LiveTests.play
    pair = test_live.LiveTests.pair

    async def asyncSetUp(self):
        await test_live.LiveTests.asyncSetUp(self)
        self.bridge.cfg.update(defer_playback=True)
        self.bridge.provider.transcribe = True
        self.bridge.dialog = Dialog(30, None, True)

    async def test_slow_tool_cancel_then_fresh_topic_without_replaying_action(self):
        ref = await self.capture()
        first = self.peers[0]
        waiting = asyncio.create_task(self.pair(ref))
        await asyncio.wait_for(first.answer.wait(), 1)
        input_events(first, "u1", "A question about the studio")
        old = self.bridge.current.trace
        await asyncio.wait_for(old.user_ready.wait(), 1)
        first.queue.put_nowait(
            dict(type="response.output_item.added", item=call("home_status"))
        )
        await asyncio.sleep(0.01)
        secondref = await self.capture()
        self.assertIsNone(await asyncio.wait_for(waiting, 1))
        self.assertEqual(old.data["outcome"], "interrupted")
        self.assertEqual(old.data["calls"][0]["state"], "not_executed")
        await asyncio.wait_for(first.closed.wait(), 1)
        current = self.peers[-1]
        self.assertIsNot(first, current)
        pending = asyncio.create_task(self.pair(secondref))
        await asyncio.wait_for(current.answer.wait(), 1)
        input_events(current, "u2", "And now?")
        answer(current, "answer2", "Fresh answer.")
        self.assertEqual(await self.read(await pending), test_live.PCM)
        items = [
            i["item"] for i in current.sent if i["type"] == "conversation.item.create"
        ]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["type"], "message")
        self.assertIn("studio", str(items))
        self.assertNotIn("home_status", str(items))
        self.assertNotIn("studio", self.log.getvalue())
        self.assertNotIn("Fresh answer", self.log.getvalue())

    async def test_interrupt_during_playback_retains_user_but_not_unheard_reply(self):
        pending = asyncio.create_task(self.pair(await self.capture()))
        first = self.peers[0]
        await asyncio.wait_for(first.answer.wait(), 1)
        input_events(first, "u1", "Fixture topic")
        first.queue.put_nowait(
            dict(
                type="response.output_audio_transcript.delta",
                item_id="part",
                delta="Only partial",
            )
        )
        first.delta()
        async with self.play(await pending) as c:
            self.assertTrue(AudioChunk.is_type((await c.read_event()).type))
            trace = self.bridge.current.trace
            second = await self.capture()
            self.assertTrue(AudioStop.is_type((await c.read_event()).type))
        self.assertEqual(trace.data["assistant"][0]["state"], "partial")
        self.assertEqual(trace.data["outcome"], "interrupted")
        p = self.peers[-1]
        ref = asyncio.create_task(self.pair(second))
        await asyncio.wait_for(p.answer.wait(), 1)
        input_events(p, "u2", "follow up")
        answer(p, "msg", "OK")
        self.assertEqual(await self.read(await ref), test_live.PCM)
        self.assertIn("Fixture topic", str(p.sent))
        self.assertNotIn("Only partial", str(p.sent))

    async def test_failure_cue_and_no_automatic_continuation(self):
        self.bridge.provider.transcribe = False
        ref = await self.capture()
        self.bridge.current.listen_again = True
        with patch("live.FIRST_AUDIO_TIMEOUT", 0.08):
            async with self.client() as c:
                await c.write_event(Transcript(ref, context=test_live.CTX).event())
                reply = Handled.from_event(await c.read_event())
        self.assertFalse(reply.continue_conversation)
        self.assertEqual(await self.read(reply.text), test_live.CUE)
        self.assertIsNone(self.bridge.current)

    async def test_idle_without_pair_keeps_no_transcript(self):
        ref = await self.capture()
        self.assertIsNone(await self.pair(ref, dict(test_live.CTX, device_id="wrong")))
        self.assertFalse(self.bridge.dialog.recent)
