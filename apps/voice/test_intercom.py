"""Synthetic sound only. No devices, credentials or local recordings."""

import asyncio
import base64
import io
import sys
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(
    0, str(Path(__file__).parent / "home_assistant/custom_components/jarvis_input")
)
import intercom as ic
from household import speech_gate
from intercom_reply import Replies

VOICE = b"\x11\x00\xef\xff" * 4000
CALL = "a" * 32
ROOMS = [ic.Room("one", "Study"), ic.Room("two", "Loft")]


class Calls(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.rooms = list(ROOMS)
        self.played = []
        self.gate = asyncio.Event()

        async def play(leg, clip):
            self.played.append((leg.room.name, clip))
            if leg.reply:
                leg.phase = "listening"
                await self.gate.wait()
                leg.append(VOICE)
            else:
                leg.phase = "sent"

        self.hub = ic.Hub(lambda: self.rooms, play, asyncio.create_task)
        self.msg = {
            "op": "send",
            "call": CALL,
            "target": "one",
            "reply": True,
            "audio": base64.b64encode(VOICE).decode(),
        }

    def tearDown(self):
        self.hub.close()

    async def test_single_room_gets_unmodified_audio_and_one_private_reply(self):
        self.hub.handle("owner", self.msg)
        await asyncio.sleep(0)
        self.assertEqual(self.played, [("Study", VOICE)])
        with self.assertRaises(ValueError):
            self.hub.handle("other", {"op": "poll", "call": CALL})
        self.gate.set()
        await asyncio.sleep(0.01)
        response = self.hub.handle("owner", {"op": "poll", "call": CALL})
        self.assertTrue(response["done"])
        self.assertEqual(base64.b64decode(response["rooms"][0]["audio"]), VOICE)
        self.hub.handle("owner", {"op": "cancel", "call": CALL})
        self.assertFalse(self.hub.active)

    async def test_all_and_partial_delivery(self):
        self.rooms += [ic.Room("three", "Den", "busy")]
        self.hub.handle("owner", dict(self.msg, target="all", reply=False))
        await asyncio.sleep(0.01)
        result = self.hub.handle("owner", {"op": "poll", "call": CALL})
        self.assertEqual({x[0] for x in self.played}, {"Study", "Loft"})
        self.assertEqual(
            [x["phase"] for x in result["rooms"]], ["sent", "sent", "busy"]
        )

    async def test_cancel_stops_return_and_cannot_replay_call(self):
        self.hub.handle("owner", self.msg)
        await asyncio.sleep(0)
        leg = self.hub.active.legs[0]
        self.hub.handle("owner", {"op": "cancel", "call": CALL})
        self.assertFalse(leg.append(VOICE))
        self.assertFalse(leg.pcm)
        with self.assertRaises(ValueError):
            self.hub.handle("owner", self.msg)

    async def test_no_fallback_and_no_overlap(self):
        for bad in (
            {"target": "bogus"},
            {"target": ""},
            {"reply": "false"},
            {"audio": "!"},
            {"audio": "AAAA"},
            {"audio": base64.b64encode(bytes(64000)).decode()},
            {"audio": base64.b64encode(VOICE * 32).decode()},
            {"op": "listen"},
            {"target": ["one"]},
            {"call": "short"},
        ):
            with self.assertRaises(ValueError):
                self.hub.handle("owner", dict(self.msg, **bad))
        self.assertFalse(self.played)
        self.hub.handle("owner", self.msg)
        with self.assertRaises(ValueError):
            self.hub.handle("owner", dict(self.msg, call="c" * 32))

    def test_wav_includes_entire_turn_and_an_audible_handoff(self):
        with wave.open(io.BytesIO(ic.message_wav(VOICE, b"\x01\x02" * 2000))) as stream:
            self.assertEqual(
                (stream.getnchannels(), stream.getsampwidth(), stream.getframerate()),
                (1, 2, 16000),
            )
            pcm = stream.readframes(stream.getnframes())
            self.assertIn(VOICE, pcm)
            self.assertIn(b"\x01\x02" * 2000, pcm)
            self.assertTrue(any(pcm[-6000:]))

    async def test_lost_caller_expires_and_clears_private_buffers(self):
        from unittest.mock import patch

        with patch.object(ic, "LEASE", 0.02):
            self.hub.handle("owner", self.msg)
            await asyncio.sleep(0)
            leg = self.hub.active.legs[0]
            leg.append(VOICE)
            await asyncio.sleep(0.04)
            self.assertFalse(leg.pcm)
            self.assertTrue(leg.closed.is_set())
            self.assertIsNone(self.hub.active)
            self.gate.set()

    async def test_resume_return_at_exact_byte_offset(self):
        self.hub.handle("owner", self.msg)
        await asyncio.sleep(0)
        leg = self.hub.active.legs[0]
        self.assertFalse(leg.append(VOICE * 30))
        self.assertEqual(len(leg.pcm), ic.REPLY * ic.SECOND)
        poll = {"op": "poll", "call": CALL}
        part = self.hub.handle("owner", poll)["rooms"][0]
        data = base64.b64decode(part["audio"])
        self.assertTrue(part["more"])
        more = self.hub.handle("owner", {**poll, "offsets": {"one": len(data)}})[
            "rooms"
        ][0]
        self.assertFalse(more["more"])
        self.assertEqual(data + base64.b64decode(more["audio"]), leg.pcm)
        with self.assertRaises(ValueError):
            self.hub.handle("owner", {**poll, "offsets": {"one": 1}})


class IntercomRouting(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.drive = {}
        self.events = {}
        self.runtime = NS(
            pipeline_runs=NS(_pipeline_runs={"p": self.drive}),
            pipeline_debug={"p": self.events},
            device_audio_queues={},
        )
        self.router = Replies(
            self.runtime,
            "p",
            "stt.test",
            lambda queue: NS(queue=queue, overflow=False),
            speech_gate,
        )
        self.allowed = True

    def invite(self, room):
        r = room.key
        leg = ic.Leg(room, True)
        self.drive[r] = NS(
            id=r,
            device_id=r,
            satellite_id="sat." + r,
            start_stage="stt",
            end_stage="stt",
            pipeline=NS(stt_engine="stt.test", prefer_local_intents=False),
        )
        self.events[r] = NS(events=[])
        return leg, self.router.invite(r, "sat." + r, leg, lambda: self.allowed)

    async def frames(self, r, voice=True, clone=False):
        for idx in range(20):
            await asyncio.sleep(0)
            if voice and idx == 2:
                self.events[r].events.append(NS(type="stt-vad-start"))
            frame = bytes([idx, ord(r[0])]) * 320
            self.runtime.device_audio_queues[r].queue.put_nowait(frame)
            yield bytes(bytearray(frame)) if clone else frame

    async def test_simultaneous_replies_stay_in_their_own_rooms(self):
        left, a = self.invite(ROOMS[0])
        right, b = self.invite(ROOMS[1])
        with a, b:
            await asyncio.gather(
                self.router.capture(self.frames("one")),
                self.router.capture(self.frames("two")),
            )
            self.assertEqual(left.pcm[1::2], b"o" * 6400)
            self.assertEqual(right.pcm[1::2], b"t" * 6400)
            with self.assertRaises(ValueError):
                await self.router.capture(self.frames("one"))
        self.assertFalse(self.runtime.device_audio_queues)

    async def test_no_speech_or_hangup_returns_no_audio(self):
        leg, a = self.invite(ROOMS[0])
        with a:
            await self.router.capture(self.frames("one", voice=False))
        self.assertFalse(leg.pcm)
        leg, a = self.invite(ROOMS[0])
        with a:
            leg.clear()
            await self.router.capture(self.frames("one"))
        self.assertFalse(leg.pcm)

    async def test_unwitnessed_frame_wrong_pipeline_and_debug_recording_blocked(self):
        for case in ["copy", "identity", "assistant", "recording", "other"]:
            leg, a = self.invite(ROOMS[0])
            run = self.drive["one"]
            if case == "identity":
                run.satellite_id = "sat.two"
            if case == "assistant":
                run.end_stage = "tts"
            if case == "recording":
                run.debug_recording_queue = object()
            if case == "other":
                run.pipeline.stt_engine = "stt.other"
            with a, self.assertRaises(ValueError):
                await self.router.capture(self.frames("one", clone=case == "copy"))
            self.assertFalse(leg.pcm)

    async def test_existing_audio_capture_is_preserved(self):
        existing = object()
        self.runtime.device_audio_queues["one"] = existing
        _, a = self.invite(ROOMS[0])
        with self.assertRaises(ValueError), a:
            pass
        self.assertIs(self.runtime.device_audio_queues["one"], existing)
