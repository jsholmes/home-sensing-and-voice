"""Synthetic room-learning and provider races. No sockets, voices or household data."""

import asyncio
import base64
import json
import tempfile
import time
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from diagnostics import Record
from fast_control import CHIME, remember
from live import Turn
from live_session import generate
from live_tools import Tools
from room_skills import Learning, Plan, verified

AREA = "North Suite"
HALL = "Landing"
STAMP = "3" * 64
ASK = "Turn off the lights."
OFF = Plan(AREA, "light", "off", (AREA,))
OUTSIDE = Plan(AREA, "light", "off", (HALL,))
BOTH = Plan(AREA, "light", "off", (AREA, HALL))
SHADE = Plan(AREA, "shade", "close", (AREA,))


def receipt(p, status="ok", digest=STAMP):
    return {
        "status": status,
        "targets": len(p.rooms),
        "confirmed": len(p.rooms),
        "_binding": digest,
        "steps": [dict(s, confirmed=1, sent=1, targets=1) for s in p.steps],
    }


def record(p=OFF, text=ASK, turn="1" * 16):
    return {
        "id": turn,
        "voice_area": p.origin,
        "outcome": "answer_written",
        "started": datetime.fromtimestamp(time.time() - 3, UTC).isoformat(),
        "finished": True,
        "times_ms": {"input_end": 1900, "first_write": 4700, "submitted": 1930},
        "events": [{"event": "response", "usage": {"total_tokens": 127}}],
        "calls": [
            dict(
                layer="adapter",
                name="home_control",
                state="returned",
                arguments={"steps": p.steps},
                result=receipt(p),
                start_ms=3901,
                end_ms=3950,
            )
        ],
        "user": {"text": text, "state": "complete", "source": "realtime"},
    }


class Vocabulary(unittest.TestCase):
    def test_exact_command(self):
        for text in (
            "Turn off the lights.",
            "Hey Jarvis, could you please turn the lights off?",
            "Switch off the North Suite lights!",
            "Will you turn off the lights in this room, please?",
        ):
            self.assertTrue(OFF.matches(text.lower()), text)
        self.assertTrue(SHADE.matches("close the blinds all the way"))
        self.assertFalse(SHADE.matches("close the blinds halfway"))
        self.assertTrue(BOTH.matches(BOTH.phrase().lower()))
        for p in (OFF, OUTSIDE, SHADE, BOTH):
            self.assertFalse(p.matches(p.phrase(True).lower()))
            self.assertTrue(p.matches(p.phrase().lower()))

    def test_explicit_tv_request_only(self):
        for action, text in (
            ("pause", "pause the tv"),
            ("resume", "resume the north suite apple tv"),
            ("HBO Max", "open hbo on the tv"),
            ("Disney+", "launch disney plus on the tv here"),
        ):
            p = Plan(AREA, "tv", action, (AREA,))
            self.assertTrue(p.matches(text))
            self.assertTrue(p.matches(p.phrase().lower()))
            for phrase in (
                "pause",
                "pause the show",
                "play music",
                "open hbo",
                "resume the south suite tv",
                "if i say open hbo on the tv",
                "pause the tv after this episode",
            ):
                self.assertFalse(p.matches(phrase))
            name, args = p.operation()
            result = {
                "status": "ok",
                "_binding": STAMP,
                "_area": AREA,
                "_source": action,
            }
            self.assertEqual(
                p,
                verified(
                    dict(
                        layer="adapter",
                        name=name,
                        arguments=args,
                        state="returned",
                        result=result,
                    ),
                    AREA,
                ).plan,
            )
            result["_area"] = "South Suite"
            self.assertIsNone(
                verified(
                    dict(
                        layer="adapter",
                        name=name,
                        arguments=args,
                        state="returned",
                        result=result,
                    ),
                    AREA,
                )
            )

    def test_polite_prefix_and_ambient_trailing_speech(self):
        p = Plan("Upper Bedroom", "light", "off", ("Landing",))
        words = "wonderful. can you turn off the hall lights that are outside the upper bedroom?"
        self.assertTrue(p.matches(words, "Landing"))
        self.assertFalse(
            p.matches(words + " this is a conversation about a film.", "Landing")
        )
        self.assertFalse(p.matches("no. " + words, "Landing"))
        self.assertTrue(SHADE.matches("lower the shades all the way"))
        self.assertFalse(SHADE.matches("lower the shades a bit"))
        self.assertTrue(SHADE.matches("fully close the shades"))

    def test_context_and_negatives(self):
        for text in (
            "don't turn off the lights",
            "don't",
            "turn off the lights unless it is dark",
            "turn off the lights, no wait",
            "turn off the lights and open the blinds",
            "if i say turn off the lights",
            "turn off the lights in ten minutes",
            "the lights are off",
            "turn off the lights. turn them on",
            "turn them off",
            "turn off the light",
            "turn off every light",
            "please turn off the lights except one",
            "can i turn off the lights?",
            "turn off the lights in the other room",
            "turn off north suite lights downstairs",
            "turn off the lights or switch them on",
            "turn off the light switch",
        ):
            self.assertFalse(OFF.matches(text), text)
        for room in (
            "",
            "all",
            "everywhere",
            "Unassigned",
            "Here",
            "House",
            "A and B",
            "X\nY",
        ):
            with self.assertRaises(ValueError):
                Plan(AREA, "light", "off", (room,))
        for kind, action in (
            ("climate", "set"),
            ("light", "set"),
            ("shade", "stop"),
            ("pool", "off"),
            ("scene", "activate"),
        ):
            with self.assertRaises(ValueError):
                Plan(AREA, kind, action, (AREA,))


class Fixture:
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()
        self.db = Learning(self.folder)


class Books(Fixture, unittest.TestCase):
    def test_no_replay_of_arbitrary_model_data(self):
        for field, val in (
            ("outcome", "denied"),
            ("followup_decision", "STOP"),
            ("followup", True),
            ("user", {"state": "complete", "text": ASK, "source": "backup"}),
            ("user", {"state": "partial", "text": ASK, "source": "realtime"}),
        ):
            self.assertIsNone(self.db.observe({**record(), field: val}), field)
        for mutation in (
            "missing",
            "unknown",
            "partial",
            "unconfirmed",
            "mismatch",
            "preview",
            "model",
            "mixed",
            "double",
            "raw",
        ):
            d = record()
            c = d["calls"][0]
            if mutation == "missing":
                c["result"].pop("_binding")
            if mutation == "unknown":
                c["result"]["steps"][0]["room"] = "Unexpected"
            if mutation == "partial":
                c["result"]["confirmed"] = 0
            if mutation == "unconfirmed":
                c["result"]["steps"][0]["sent"] = 0
            if mutation == "mismatch":
                c["arguments"]["_expect"] = "x" * 64
            if mutation == "preview":
                c["arguments"]["preview"] = True
            if mutation == "model":
                c["layer"] = "model"
            if mutation == "mixed":
                c["arguments"]["steps"][0]["name"] = "Desk"
            if mutation == "double":
                d["calls"].append(c)
            if mutation == "raw":
                d["user"]["text"] = "I never asked to turn off the lights"
            self.assertIsNone(self.db.observe(d), mutation)
        self.assertEqual([], self.db.available(AREA))

    def test_estimated_generation_cost_only_when_usage_is_complete(self):
        from room_skills import reply_cost

        model = "gpt-realtime-2.1"
        usage = {
            "total_tokens": 240,
            "input_tokens": 175,
            "output_tokens": 65,
            "input_token_details": {
                "text_tokens": 110,
                "audio_tokens": 65,
                "cached_tokens": 80,
                "cached_tokens_details": {"text_tokens": 60, "audio_tokens": 20},
            },
            "output_token_details": {"text_tokens": 35, "audio_tokens": 30},
        }
        data = [{"event": "response", "status": "completed", "usage": usage}]
        self.assertAlmostEqual(reply_cost(model, data), 0.004432)
        self.assertIsNone(reply_cost("other", data))
        self.assertIsNone(reply_cost(model, []))
        usage["input_token_details"]["cached_tokens_details"] = {
            "text_tokens": 80,
            "audio_tokens": 10,
        }
        self.assertIsNone(reply_cost(model, data))
        usage["input_token_details"] = "[redacted]"
        self.assertIsNone(reply_cost(model, data))

    def test_late_recognition_failure_quarantines_only_the_same_plan(self):
        self.db.observe(record())
        failed = record(turn="4" * 16)
        failed["calls"][0]["result"] = {"status": "unavailable"}
        failed["calls"][0]["arguments"]["steps"][0]["room"] = "Other"
        self.assertIsNone(self.db.observe(failed))
        self.assertEqual(len(self.db.available(AREA)), 1)
        failed["calls"][0]["arguments"]["steps"][0]["room"] = "here"
        self.assertEqual(self.db.observe(failed), OFF.id)
        self.assertFalse(self.db.available(AREA))
        self.assertEqual(self.db.report()["skills"][0]["issue"], "unavailable")
        self.db.observe(record(turn="5" * 16))
        self.assertEqual(len(self.db.available(AREA)), 1)

    def test_history_and_opt_out(self):
        self.assertEqual(self.db.observe(record()), OFF.id)
        self.assertIsNone(self.db.observe(record()))
        self.assertIsNotNone(Learning(self.folder).match(AREA, ASK.lower()))
        self.assertIsNone(self.db.match("South Suite", ASK.lower()))
        self.assertNotIn(ASK.encode(), self.db.path.read_bytes())
        self.assertEqual(self.db.path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(STAMP, json.dumps(self.db.report()))
        with patch("room_skills.time.time", return_value=time.time() + 31 * 86400):
            self.assertEqual([], self.db.available(AREA))
            self.assertEqual("expired", self.db.report()["skills"][0]["issue"])
        self.db.change(OFF.id, {"action": "pause"})
        self.assertEqual([], self.db.available(AREA))
        self.db.observe(record(turn="2" * 16))
        self.assertEqual([], self.db.available(AREA))
        self.db.change(OFF.id, {"action": "resume"})
        self.assertEqual(1, len(self.db.available(AREA)))
        with self.assertRaises(ValueError):
            self.db.change(OFF.id, {"action": "resume", "code": "injected"})
        self.db.change(OFF.id, {"action": "forget"})
        self.assertEqual([], self.db.report()["skills"])

    def test_relationship_is_local_and_revocable(self):
        with self.assertRaises(ValueError):
            self.db.remember_hall(AREA, HALL, "1" * 16)
        self.db.observe(record(OUTSIDE, "yes please"), commissioned=True)
        self.db.observe(record(BOTH, "yes please", "2" * 16), commissioned=True)
        text = "turn off the hall lights that are outside the north suite"
        self.assertIsNone(self.db.match(AREA, text))
        self.db.remember_hall(AREA, HALL, "1" * 16)
        self.assertEqual(OUTSIDE, self.db.match(AREA, text).plan)
        for phrasing in (
            "turn off the lights outside our north suite",
            "turn off the lights in the hallway outside the north suite",
            "turn off the hallway lights outside north suite",
        ):
            self.assertEqual(OUTSIDE, self.db.match(AREA, phrasing).plan)
        self.assertEqual(
            BOTH,
            self.db.match(
                AREA,
                "turn off the lights in the north suite and also the hallway lights outside of it?",
            ).plan,
        )
        self.assertIsNone(self.db.match("South Suite", text))
        link = self.db.report()["relations"][0]
        self.db.change(link["id"], {"action": "pause"})
        self.assertIsNone(self.db.match(AREA, text))
        self.db.change(link["id"], {"action": "resume"})
        self.assertIsNotNone(self.db.match(AREA, text))
        self.db.change(link["id"], {"action": "forget"})
        self.assertIsNone(self.db.match(AREA, text))

    def test_wrong_room_feedback_pauses_the_relationship(self):
        self.db.observe(record(OUTSIDE, "yes"), commissioned=True)
        self.db.remember_hall(AREA, HALL, "1" * 16)
        self.db.flag(OUTSIDE.id, "correction")
        self.assertTrue(self.db.report()["relations"][0]["paused"])

    def test_contradictory_evidence_never_resolves_by_row_order(self):
        self.db.observe(record())
        self.db.observe(
            record(Plan(AREA, "light", "off", ("North Suite".upper(),)), turn="7" * 16),
            commissioned=True,
        )
        self.assertIsNone(self.db.match(AREA, "turn off the north suite lights"))


class Wire:
    def __init__(self):
        self.events = asyncio.Queue()
        self.sent = []
        self.started = asyncio.Event()

    async def send(self, data):
        item = json.loads(data)
        self.sent.append(item)
        if item["type"] == "response.create":
            self.started.set()

    async def recv(self):
        return json.dumps(await self.events.get())

    def answer(self):
        self.events.put_nowait(
            dict(
                type="response.output_audio.delta",
                delta=base64.b64encode(b"\x01\x01" * 32).decode(),
            )
        )
        self.events.put_nowait(
            dict(type="response.done", response=dict(status="completed", output=[]))
        )


class Race(Fixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.db.observe(record())
        self.w = Wire()
        self.t = t = Turn(1, True, True)
        t.paired.set()
        t.trace = Record(None, 1, "fiction", t.start, "audio", "asr")
        t.trace.data["voice_area"] = AREA
        t.mark("input_end")
        self.calls = []
        self.result = receipt(OFF)

        async def exchange(name, args, mode):
            self.calls.append((name, args))
            t.trace.end(t.trace.begin(name, args, "adapter"), self.result)
            return {k: v for k, v in self.result.items() if k != "_binding"}

        t.tools = Tools(None, None, t, False, None, native=True, area=AREA)
        t.tools.learning = self.db
        t.tools._exchange = exchange

    async def run_turn(self, **opts):
        t = self.t
        async with asyncio.timeout(3):
            return await generate(
                self.w, {}, t.offer, t.mark, tools=t.tools, trace=t.trace, **opts
            )

    async def complete(self):
        t = self.t
        t.trace.finish("answer_written", None, t.times, True)
        await remember(self.db, t.trace, None)
        return self.db.report()["skills"][0]

    async def test_fast_before_response_no_generation(self):
        t = self.t
        t.trace.input(ASK, "complete", "realtime")
        self.assertTrue(await self.run_turn())
        self.assertEqual(
            [msg["type"] for msg in self.w.sent], ["input_audio_buffer.commit"]
        )
        self.assertTrue(t.tools.completed_locally)
        self.assertEqual(
            self.calls, [("home_control", {"steps": OFF.steps, "_expect": STAMP})]
        )
        self.assertEqual(CHIME, t.outgoing.get_nowait())
        self.assertEqual(
            "blocked",
            (await t.tools.invoke("home_control", {"steps": OFF.steps}))["status"],
        )
        info = await self.complete()
        self.assertEqual(
            (info["fast"], info["no_generation"], info["attempts"]), (1, 1, 2)
        )
        self.assertEqual(127, info["saved_tokens"])
        self.assertEqual(2001, info["first_ms"])
        self.assertTrue(info["saved_ms"] > 0)

    async def test_near_repeat_waits_only_for_a_final_caption(self):
        self.t.times["input_end"] = self.t.start + 1.9
        task = asyncio.create_task(self.run_turn())
        await asyncio.sleep(0.025)
        self.t.trace.input(ASK, "partial", "realtime")
        self.assertFalse(self.w.started.is_set())
        self.assertFalse(self.calls)
        self.t.trace.input(ASK, "complete", "realtime")
        self.assertTrue(await task)
        self.assertEqual(len(self.calls), 1)
        self.assertFalse(self.w.started.is_set())

    async def test_transcript_during_draft(self):
        task = asyncio.create_task(self.run_turn())
        await self.w.started.wait()
        self.w.events.put_nowait(dict(type="response.created"))
        await asyncio.sleep(0.005)
        self.t.trace.input(ASK, "complete", "realtime")
        await task
        self.assertEqual(1, len(self.calls))
        info = await self.complete()
        self.assertEqual((info["fast"], info["no_generation"]), (1, 0))
        self.assertIsNone(info["saved_tokens"])

    async def test_split_preferences_are_local_and_narrow(self):
        from room_skills import preference_server, request_change

        path = self.folder / "learning.sock"
        server = await preference_server(self.db, path)
        async with server:
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            await asyncio.to_thread(request_change, path, OFF.id, {"action": "pause"})
            self.assertFalse(self.db.available(AREA))
            with self.assertRaises(ValueError):
                await asyncio.to_thread(request_change, path, OFF.id, {"action": "run"})
            with self.assertRaises(LookupError):
                await asyncio.to_thread(
                    request_change, path, "e" * 24, {"action": "forget"}
                )
            for data in (
                b"run " + OFF.id.encode() + b"\n",
                b"resume " + OFF.id.encode() + b"\nx",
                b"x" * 65 + b"\n",
            ):
                r, w = await asyncio.open_unix_connection(str(path))
                w.write(data)
                w.write_eof()
                self.assertEqual(await r.read(), b"")
                w.close()
            self.assertFalse(self.db.available(AREA))
            await asyncio.to_thread(request_change, path, OFF.id, {"action": "resume"})
            self.assertTrue(self.db.available(AREA))
            await asyncio.to_thread(request_change, path, OFF.id, {"action": "forget"})
            self.assertFalse(self.db.report()["skills"])

    async def test_user_pauses_between_capture_and_recognition(self):
        task = asyncio.create_task(self.run_turn())
        await self.w.started.wait()
        self.db.change(OFF.id, {"action": "pause"})
        self.t.trace.input(ASK, "complete", "realtime")
        self.w.answer()
        await task
        self.assertFalse(self.calls)
        self.assertNotEqual(CHIME, self.t.outgoing.get_nowait())

    async def test_model_first_never_interrupted_or_replayed(self):
        self.w.answer()
        await self.run_turn()
        self.t.trace.input(ASK, "complete", "realtime")
        self.assertFalse(self.calls)
        self.assertFalse(self.t.tools.completed_locally)
        self.assertNotEqual(CHIME, self.t.outgoing.get_nowait())

    async def test_dropped_or_changed_never_retried(self):
        self.result = {"status": "changed"}
        self.t.trace.input(ASK, "complete", "realtime")
        self.w.answer()
        await self.run_turn()
        self.assertEqual(1, len(self.calls))
        self.assertFalse(self.t.tools.completed_locally)
        self.assertEqual(self.w.sent[-1]["response"]["tools"], [])
        info = await self.complete()
        self.assertEqual("changed", info["issue"])
        self.assertFalse(self.db.available(AREA))
        self.assertEqual((1, 2), (info["success"], info["attempts"]))

    async def test_uncertain_draft_is_drained_without_running_any_call(self):
        self.result = {"status": "unconfirmed"}
        task = asyncio.create_task(self.run_turn())
        await self.w.started.wait()
        self.t.trace.input(ASK, "complete", "realtime")
        await asyncio.sleep(0.025)
        self.w.events.put_nowait(
            dict(
                type="response.done",
                response={
                    "output": [
                        {
                            "type": "function_call",
                            "name": "home_control",
                            "call_id": "draft",
                        }
                    ]
                },
            )
        )
        self.w.answer()
        await task
        self.assertEqual(1, len(self.calls))
        self.assertEqual("none", self.w.sent[-1]["response"]["tool_choice"])
        self.assertFalse(self.db.available(AREA))

    async def test_gate_first_and_only_complete_final_asr(self):
        self.t.trace.input(ASK, "complete", "realtime")
        self.t.trace.data.update(followup=True, followup_decision="pending")
        self.w.events.put_nowait(
            dict(
                type="response.done",
                response={
                    "status": "completed",
                    "metadata": {"kind": "followup_gate"},
                    "output": [
                        {
                            "type": "message",
                            "role": "assistant",
                            "status": "completed",
                            "content": [{"type": "output_text", "text": "STOP"}],
                        }
                    ],
                },
            )
        )
        self.assertFalse(await self.run_turn(screen_followup=True))
        self.assertFalse(self.calls)

    async def test_recall_is_local_read_only_and_cannot_replay(self):
        tools = self.t.tools
        tools.allow_recall()
        ignored = await tools.invoke(
            "recall_room_skills", {"kind": "any", "can_write": True}
        )
        self.assertEqual("invalid", ignored["status"])
        info = await tools.invoke("recall_room_skills", {"kind": "light"})
        self.assertEqual(
            [
                {
                    "tool": "home_control",
                    "arguments": {"steps": OFF.steps},
                    "verified_count": 1,
                }
            ],
            info["past_methods"],
        )
        self.assertNotIn(STAMP, str(info))
        self.assertNotIn(ASK, str(info))
        self.assertFalse(self.calls)
        self.assertFalse(tools.used)
        self.assertEqual(
            "blocked",
            (await tools.invoke("recall_room_skills", {"kind": "any"}))["status"],
        )

    async def test_model_cannot_pass_a_private_binding(self):
        result = await self.t.tools.invoke(
            "home_control", {"steps": OFF.steps, "_expect": STAMP}
        )
        self.assertEqual("invalid", result["status"])
        self.assertFalse(self.calls)

    async def test_correction_pauses_prior_plan_only_in_same_conversation(self):
        self.t.trace.data.update(record())
        self.t.trace.data["session"] = "fiction"
        new = Record(None, 2, "fiction", time.monotonic(), "audio", "asr", True)
        new.data.update(voice_area=AREA, followup_decision="KEEP")
        new.input("No, wrong room.", "complete", "realtime")
        await remember(self.db, new, self.t.trace)
        self.assertEqual("correction", self.db.report()["skills"][0]["issue"])
        self.assertFalse(self.db.available(AREA))
