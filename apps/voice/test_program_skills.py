"""No hardware, credentials, networks or recorded conversations."""

import asyncio
import copy
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, patch

import test_combined as c
from fast_control import CHIME, remember
from live_session import generate
from room_skills import (
    Learning,
    Plan,
    candidates,
    caption,
    lesson_operation,
    ordered_plan,
    verified,
)
from test_room_skills import Wire

WORDS = "First extinguish the lamps here. Afterwards resume the television."
LIGHT = {"kind": "light", "action": "off"}
RESUME = {"kind": "television", "action": "resume"}
STEPS = [LIGHT, RESUME]
APP = dict(kind="television", action="open_app", app="Festival+")
SOUND = dict(kind="tv_volume", action="lower_to", value=48)


class TestIR(unittest.TestCase):
    def test_order_is_identity_and_never_a_rule_for_speech(self):
        for steps in (
            STEPS,
            [APP, LIGHT],
            [SOUND, RESUME],
            [
                dict(kind="fan", action="on"),
                dict(kind="shade", action="set", value=32),
                dict(LIGHT, name="Lamp"),
            ],
        ):
            plan = ordered_plan(c.ROOM, dict(steps=steps))
            self.assertEqual(plan, Plan.decode(json.dumps(plan.body)))
            self.assertNotEqual(
                plan.id, ordered_plan(c.ROOM, dict(steps=steps[::-1])).id
            )
            self.assertFalse(plan.matches(plan.phrase()))
            self.assertEqual(
                plan.operation(),
                ("room_program", dict(steps=[dict(s, room="here") for s in steps])),
            )
            self.assertIn(" then ", plan.phrase())
            self.assertEqual(
                lesson_operation(c.ROOM, [("room_program", dict(steps=steps))]),
                lesson_operation(c.ROOM, [plan.operation()]),
            )

    def test_no_simplification(self):
        for step in (
            dict(RESUME, when="paused"),
            dict(RESUME, room=c.OTHER),
            dict(RESUME, extra=None),
            dict(LIGHT, action="adjust", value=3),
            dict(LIGHT, action="set", value=True),
            dict(SOUND, action="up", value=3),
            dict(kind="viewing", action="end"),
            dict(APP, app="App Store"),
            dict(APP, app=3),
            dict(RESUME, app="ABC"),
            dict(kind="speaker", action="mute"),
            dict(kind="tv", action="resume"),
            dict(RESUME, source="other"),
        ):
            with self.subTest(step=step):
                self.assertIsNone(
                    lesson_operation(
                        c.ROOM, [("room_program", dict(steps=[LIGHT, step]))]
                    )
                )
        for invalid in (
            {"steps": [LIGHT]},
            {"steps": STEPS, "_expect": "1" * 64},
            {"steps": [RESUME, APP]},
            {"steps": [LIGHT, LIGHT]},
        ):
            self.assertIsNone(ordered_plan(c.ROOM, invalid))

    def test_app_and_receiver_each_need_their_own_proof(self):
        rows = [
            dict(kind="television", action="open_app", status="ok", verified_app=True),
            dict(SOUND, status="ok", source="apple_tv", confirmed=True, level=48),
        ]
        raw = dict(
            calls=[
                dict(
                    layer="adapter",
                    name="room_prepare",
                    state="returned",
                    arguments=dict(steps=[APP, SOUND]),
                    result=dict(status="prepared", facts={}),
                ),
                dict(
                    layer="adapter",
                    name="room_run",
                    state="returned",
                    arguments=dict(indices=[0, 1]),
                    result=dict(
                        status="ok", steps=rows, _area=c.ROOM, _binding="e" * 64
                    ),
                ),
            ]
        )
        self.assertEqual(verified(candidates(raw)[0], c.ROOM).count, 2)
        for i, override in [
            (0, dict(verified_app=1)),
            (1, dict(level=47)),
            (1, dict(source="other")),
            (1, dict(confirmed=False)),
            (1, dict(status="partial")),
        ]:
            data = copy.deepcopy(raw)
            data["calls"][-1]["result"]["steps"][i].update(**override)
            self.assertIsNone(verified(candidates(data)[0], c.ROOM))


class OrderedSkills(unittest.IsolatedAsyncioTestCase):
    new_turn = c.Combined.new_turn
    read = c.Combined.read
    send = c.Combined.send
    service = c.Combined.service
    run_batch = c.Combined.run_batch

    def setUp(self):
        c.Combined.setUp(self)
        self.light = replace(self.light, room=c.ROOM)
        self.policy["native_assist"] = True
        self.book = Learning(
            Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        )
        self.reset()

    def reset(self, verdict="SELF_CONTAINED", words=WORDS):
        self.player.state = "paused"
        self.points = [self.light]
        self.calls.clear()
        self.wire.clear()
        self.received.clear()
        self.turn = self.new_turn()
        self.t = c.Turn(2, True, False)
        self.t.paired.set()
        self.t.trace = c.Record(None, 2, "session", self.t.start, "voice", "asr")
        self.t.trace.data["voice_area"] = c.ROOM
        self.t.trace.input(words, "complete", "realtime")
        self.t.mark("input_end")
        self.t.mark("submitted")
        self.tools = c.Tools(None, None, self.t, True, None, native=True, area=c.ROOM)
        self.tools.enable_programs(media=True)
        self.review = AsyncMock(return_value=verdict)
        self.tools.enable_effect_review(self.review)
        self.tools.learning = self.book

    async def complete(self, outcome="answer_written"):
        self.t.trace.finish(outcome, None, self.t.times, True)
        await remember(self.book, self.t.trace, None)

    async def teach(self, steps=STEPS, *, learn=True, outcome="answer_written"):
        result = await self.run_batch(
            [c.proposal("room_program", {"steps": steps}, "c")]
        )
        self.assertEqual(result["c"]["status"], "ok", self.received)
        self.assertNotIn("_binding", str(result))
        self.review.assert_awaited_once()
        await self.complete(outcome)
        self.exact = caption(self.t.trace.data)
        skill = self.book.match(c.ROOM, self.exact, semantic=True)
        self.assertEqual(bool(skill), learn, self.received)
        return skill

    async def repeat(self, succeeds=True):
        socket = Wire()
        if not succeeds:
            socket.answer()
        async with asyncio.timeout(3):
            await generate(
                socket,
                {},
                self.t.offer,
                self.t.mark,
                tools=self.tools,
                trace=self.t.trace,
            )
        self.review.assert_not_awaited()
        if succeeds:
            self.assertEqual(self.t.outgoing.get_nowait(), CHIME)
            self.assertTrue(self.tools.completed_locally)
            self.assertFalse(
                any(item["type"] == "response.create" for item in socket.sent)
            )
        else:
            self.assertFalse(self.tools.completed_locally)
            self.assertEqual(socket.sent[-1]["response"]["tools"], [])
        return socket

    async def test_reuses_verified_program_in_order_no_new_model_round(self):
        learned = await self.teach([dict(LIGHT, room=c.ROOM, when="always"), RESUME])
        self.assertEqual(learned.count, 2)
        self.assertIsNone(self.book.match(c.ROOM, self.exact))
        self.assertIsNone(
            self.book.match(c.ROOM, self.exact + " tomorrow", semantic=True)
        )
        self.assertIsNone(self.book.match(c.OTHER, self.exact, semantic=True))
        self.assertNotIn(b"extinguish", self.book.path.read_bytes())
        self.assertIsNone(
            Learning(self.book.folder).match(c.ROOM, self.exact, semantic=True)
        )
        self.reset()
        with patch("room_program.compatible", side_effect=AssertionError):
            await self.repeat()
        self.assertEqual([a for _, a, _ in self.calls], ["turn_off", "media_play"])
        self.assertEqual([w["name"] for w in self.wire], ["room_prepare", "room_run"])
        self.assertEqual(self.wire[0]["args"]["_expect"], learned.stamp)
        await self.complete()
        row = self.book.report()["skills"][0]
        self.assertEqual(row["kind"], "ordered")
        self.assertEqual(row["recent"][0]["path"], "learned")

    async def test_partial_replay_disables_lesson_and_reports_only_evidence(self):
        await self.teach()
        self.reset()

        async def service(domain, action, args, **kw):
            if domain == "media_player":
                raise TimeoutError
            return await self.service(domain, action, args, **kw)

        self.hass.services.async_call = service
        wire = await self.repeat(False)
        self.assertEqual([a for _, a, _ in self.calls], ["turn_off"])
        self.assertEqual([w["name"] for w in self.wire], ["room_prepare", "room_run"])
        prompt = wire.sent[-1]["response"]["instructions"]
        self.assertIn('"result": "verified"', prompt)
        self.assertIn('"result": "unconfirmed"', prompt)
        self.assertNotIn("light-a", prompt)
        self.assertFalse(self.book.available(c.ROOM))
        await self.complete()
        self.assertEqual(self.book.report()["skills"][0]["issue"], "partial")

    async def test_installed_app_reuses_the_bound_name_without_an_alias_table(self):
        async def service(domain, action, args, **kw):
            if action == "select_source":
                self.player.attributes["app_name"] = args["source"]
                self.calls.append((domain, action, args["entity_id"]))
                return
            await self.service(domain, action, args, **kw)

        self.hass.services.async_call = service
        self.player.attributes["source_list"] = ["Festival+"]
        words = "Open Festival+ first then switch off the lights"
        self.reset(words=words)
        await self.teach([APP, LIGHT])
        self.player.attributes["app_name"] = "Other"
        self.reset(words=words)
        await self.repeat()
        self.assertEqual([a for _, a, _ in self.calls], ["select_source", "turn_off"])
        self.player.attributes["source_list"] = ["Other"]
        self.reset(words=words)
        await self.repeat(False)
        self.assertFalse(self.calls)

    async def test_unchanged_proposal_can_only_run_on_original_device_area(self):
        learned = await self.teach()
        self.reset()
        self.turn.origin = ("other", "assist_satellite.backup", c.ROOM)
        self.policy.update(
            device_id=self.turn.origin[0], satellite_id=self.turn.origin[1]
        )
        result = await self.tools.apply_skill(learned)
        self.assertEqual(result["status"], "changed")
        self.assertFalse(self.calls)
        self.assertFalse(self.turn.room_plan)

    async def test_change_after_prepare_still_stops_the_first_step(self):
        learned = await self.teach()
        self.reset()

        async def change(reader):
            message = await self.read(reader)
            if len(self.wire) == 1:
                self.player.attributes["app_name"] = "Replacement"
            return message

        with patch("live_tools.async_read_event", change):
            result = await self.tools.apply_skill(learned)
        self.assertEqual(result["status"], "changed")
        self.assertFalse(self.calls)

    async def test_pinned_actor_and_target_drift_stop_before_first_effect(self):
        learned = await self.teach()
        self.reset()
        self.policy["apple_tvs"][c.ROOM] = "replacement"
        await self.repeat(False)
        self.assertEqual([i["name"] for i in self.wire], ["room_prepare"])
        self.assertFalse(self.calls)
        self.assertEqual(self.wire[0]["args"]["_expect"], learned.stamp)
        self.assertFalse(self.book.available(c.ROOM))

    async def test_fixture_change_prevents_even_a_preceding_tv_action(self):
        self.reset(words="Resume the TV, then switch the lights off.")
        await self.teach(STEPS[::-1])
        self.reset(words="Resume the TV, then switch the lights off.")
        self.points = [replace(self.light, identity="other")]
        await self.repeat(False)
        self.assertFalse(self.calls)

    async def test_current_app_matters_and_unbound_older_adapter_cannot_execute(self):
        learned = await self.teach()
        self.reset()
        self.player.attributes["app_name"] = "Other player"
        result = await self.tools.apply_skill(learned)
        self.assertEqual(result["status"], "changed")
        self.assertFalse(self.calls)
        self.reset()
        self.tools._exchange = AsyncMock(return_value=dict(status="prepared", facts={}))
        self.assertEqual((await self.tools.apply_skill(learned))["status"], "changed")
        self.tools._exchange.assert_awaited_once()
        self.assertFalse(self.calls)

    async def test_proof_needs_both_halves_in_full(self):
        await self.teach()
        pair = candidates(self.t.trace.data)[0]["parts"]
        for items in ([pair[0]], pair[::-1], pair + pair):
            self.assertFalse(candidates(dict(calls=items)))
        for i, key, tamper in [
            (0, "state", "failed"),
            (1, "arguments", dict(indices=[0])),
            (1, "arguments", dict(indices=[False, True])),
            (0, "result", dict(status="prepared", facts=dict(playback="paused"))),
        ]:
            data = copy.deepcopy(pair)
            data[i][key] = tamper
            self.assertIsNone(verified(candidates(dict(calls=data))[0], c.ROOM))
        for i, fields in [
            (0, dict(confirmed=True)),
            (1, dict(status="sent")),
            (1, dict(verified_playback="paused")),
            (0, dict(targets=0)),
        ]:
            data = copy.deepcopy(pair)
            data[1]["result"]["steps"][i].update(fields)
            self.assertIsNone(verified(candidates(dict(calls=data))[0], c.ROOM))

    async def test_ordinary_or_interrupted_or_followup_does_not_teach(self):
        self.reset(verdict="MATCH")
        await self.teach(learn=False)
        self.reset()
        await self.teach(outcome="interrupted", learn=False)
        self.reset()
        self.t.trace.data["followup"] = True
        await self.teach(learn=False)
        self.assertFalse(self.book.report()["skills"])

    async def test_owner_controls_and_old_reader(self):
        learned = await self.teach()
        with self.book.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM skills").fetchone()[0], 0)
        self.book.change(learned.plan.id, dict(action="pause"))
        self.assertFalse(self.book.available(c.ROOM))
        self.book.change(learned.plan.id, dict(action="resume"))
        self.assertTrue(self.book.available(c.ROOM))
        self.book.flag(learned.plan.id, "correction")
        self.assertFalse(self.book.available(c.ROOM))
        self.book.change(learned.plan.id, dict(action="forget"))
        self.assertFalse(self.book.report()["skills"])

    async def test_denied_privileges_and_model_supplied_binding(self):
        learned = await self.teach()
        self.reset()
        self.tools.effect_review = None
        self.assertEqual((await self.tools.apply_skill(learned))["status"], "blocked")
        self.assertFalse(self.wire)
        self.reset()
        self.policy["lights"] = False
        await self.repeat(False)
        self.assertFalse(self.calls)
        self.reset()
        await self.run_batch(
            [c.proposal("room_program", dict(steps=STEPS, _expect=learned.stamp), "s")]
        )
        self.assertFalse(self.wire)
        self.assertFalse(self.calls)
