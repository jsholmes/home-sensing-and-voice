"""Read the redacted stage report after a real, synthetic Wyoming round trip."""

import asyncio
import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from realtime import CUE, Bridge
from stream_trial import Peer, stock


class TimingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.bridge = Bridge(
            {"ha": "127.0.0.1", "device": "demo", "stage_timings": True}, "dummy"
        )
        server = await asyncio.start_server(self.bridge.handle, "127.0.0.1", 0)
        await self.enterAsyncContext(server)
        self.addAsyncCleanup(self.bridge.close)
        self.port = server.sockets[0].getsockname()[1]

    async def sample(self, peer: Peer) -> tuple[bytes, list[dict]]:
        output = io.StringIO()
        with redirect_stdout(output):
            pcm = await stock(peer, self.port)
        return pcm, [
            json.loads(line)
            for line in output.getvalue().splitlines()
            if line.startswith("{")
        ]

    async def test_disabled_unless_literal_true(self) -> None:
        for option in (None, False, "yes", 1):
            self.bridge.cfg["stage_timings"] = option
            pcm, logs = await self.sample(Peer(1, delay=0))
            self.assertFalse(logs)
            self.assertNotEqual(pcm, CUE)

    async def test_across_three_sockets_and_two_modes(self) -> None:
        for n, mode in enumerate(("buffered", "preconnected"), start=1):
            self.bridge.cfg["preconnect"] = n == 2
            peer = Peer(n, delay=0.003)
            expected = b"".join(peer.frames)
            pcm, logs = await self.sample(peer)
            self.assertEqual(pcm, expected)
            self.assertEqual(len(logs), 1)
            log = logs[0]
            self.assertEqual(set(log), {"type", "sequence", "path", "result", "ms"})
            self.assertEqual(
                (log["type"], log["sequence"], log["path"], log["result"]),
                ("bridge_timing", n, mode, "answer_written"),
            )
            marks = log["ms"]
            self.assertEqual(
                list(marks),
                [
                    "input_end",
                    "paired",
                    "session_ready",
                    "submitted",
                    "first_delta",
                    "validated",
                    "reply_ready",
                    "synthesis",
                    "first_write",
                    "last_write",
                ],
            )
            self.assertEqual(marks["input_end"], 0)
            self.assertEqual(list(marks.values()), sorted(marks.values()))
            self.assertFalse(self.bridge.pending)

    async def test_busy_returns_cue_without_provider_timing(self) -> None:
        self.bridge.active = True
        pcm, logs = await self.sample(Peer(3, delay=0))
        self.assertEqual(pcm, CUE)
        self.assertEqual(logs[0]["result"], "cue_written")
        self.assertNotIn("first_delta", logs[0]["ms"])
        self.assertIn("busy", logs[0]["ms"])

    async def test_lookup_retains_separate_preamble_and_redacts_payload(self) -> None:
        class ToolPeer(Peer):
            async def recv(self) -> str:
                if self.first.is_set() and "conversation.item.create" not in self.sent:
                    return json.dumps(
                        {
                            "type": "response.done",
                            "response": {
                                "status": "completed",
                                "output": [
                                    {
                                        "type": "function_call",
                                        "name": "lookup_fact",
                                        "arguments": json.dumps(
                                            {
                                                "kind": "temperature",
                                                "room": "private-area",
                                            }
                                        ),
                                        "call_id": "secret-ref",
                                        "status": "completed",
                                    }
                                ],
                            },
                        }
                    )
                return await super().recv()

        peer = ToolPeer(1, delay=0)
        expected = b"".join(peer.frames[1:])
        pcm, logs = await self.sample(peer)
        self.assertEqual(pcm, expected)
        self.assertEqual(len(logs), 1)
        for item in ("private-area", "secret-ref", "dummy", "demo", "turn", "reply_id"):
            self.assertNotIn(item, json.dumps(logs))
        ms = logs[0]["ms"]
        self.assertLessEqual(ms["first_delta"], ms["lookup_start"])
        self.assertLessEqual(ms["lookup_start"], ms["lookup_end"])
        self.assertLessEqual(ms["lookup_end"], ms["after_lookup_delta"])
        self.assertLessEqual(ms["after_lookup_delta"], ms["validated"])

    async def test_provider_error_after_first_audio_does_not_count_as_validated(
        self,
    ) -> None:
        class Broken(Peer):
            async def recv(self) -> str:
                if self.first.is_set():
                    raise EOFError()
                return await super().recv()

        pcm, logs = await self.sample(Broken(1, delay=0))
        self.assertEqual(pcm, CUE)
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["result"], "cue_written")
        self.assertIn("failed", logs[0]["ms"])
        self.assertIn("first_delta", logs[0]["ms"])
        self.assertNotIn("validated", logs[0]["ms"])

    async def test_unclaimed_stages_expire_once_and_exclude_references(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out):
            first = self.bridge.stash("turn", b"private")
            second = self.bridge.stash("turn", b"private")
            timing = self.bridge.timing_for(second)
            self.bridge.take(second)
            reply = self.bridge.stash("reply", b"private", timing)
            for ref in (reply, first):
                self.bridge._expire(ref)
                self.bridge._expire(ref)
                self.assertIsNone(self.bridge.take(ref))
                with self.assertRaises(KeyError):
                    self.bridge.take(ref)
        for item in (reply, first, second, "private"):
            self.assertNotIn(item, out.getvalue())
        rows = [
            json.loads(line)
            for line in out.getvalue().splitlines()
            if line.startswith("{")
        ]
        self.assertEqual(
            [(r["sequence"], r["result"]) for r in rows],
            [(2, "reply_unclaimed"), (1, "input_unclaimed")],
        )

    async def test_failed_diagnostics_do_not_block_the_completed_turn(self) -> None:
        from turn import StageTimes

        timing = StageTimes(1)
        with patch("turn.print", side_effect=BrokenPipeError):
            timing.finish("answer_written")
        with patch("turn.print") as write:
            timing.finish("aborted")
            write.assert_not_called()
