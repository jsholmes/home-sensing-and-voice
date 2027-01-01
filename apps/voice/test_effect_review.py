"""Fictional requests, no keys, network, devices or scripted speech matching."""

import asyncio
import json
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch
import effect_review as review
import live_session as session
import live_tools as lt

OPEN = {"action": "open_app", "app": "Orbit"}
LIGHT = {"kind": "light", "room": "here", "action": "on"}
CASE = "Is there a way to get to Orbit on this player?"


def proposal(name="television", args=None, tag="a"):
    return {
        "name": name,
        "arguments": json.dumps(OPEN if args is None else args),
        "status": "completed",
        "call_id": tag,
    }


def answer(value="MATCH", **extra):
    return {
        "status": "completed",
        "output": [
            {"type": "reasoning"},
            {
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [
                    {
                        "type": "output_text",
                        "text": json.dumps({"decision": value, **extra}),
                    }
                ],
            },
        ],
    }


def make(label="READ", words=CASE):
    events = []
    t = NS(paired=asyncio.Event(), finished=asyncio.Event(), mark=lambda *a: None)
    t.paired.set()
    t.trace = NS(
        data={"user": {"text": words, "state": "complete", "source": "realtime"}},
        event=lambda name, **data: events.append((name, data)),
    )
    tools = lt.Tools(
        None,
        None,
        t,
        True,
        None,
        native=True,
        video=NS(perform=AsyncMock(return_value={"status": "ok"})),
        area="Cinema",
    )
    tools.combined = True
    tools.enable_tv_volume()
    tools.enable_programs(media=True)
    tools.enable_viewing(startup=True)
    tools.enable_movie()
    tools._exchange = AsyncMock(return_value={"status": "ok"})
    tools.effect_review = AsyncMock(return_value=label)
    return tools, events


async def submit(tools, *calls):
    return [
        json.loads(i["output"])
        async for i in session.tool_outputs({}, list(calls), tools, [], set())
    ]


class EffectTests(unittest.IsolatedAsyncioTestCase):
    def test_isolated_text_decision_has_no_execution_channel(self):
        payload = {
            "utterance": CASE,
            "room": "Cinema",
            "proposals": [{"tool": "television", "arguments": OPEN}],
        }
        data = review.request(payload)
        self.assertEqual(data["model"], review.MODEL)
        self.assertFalse(data["store"])
        self.assertEqual(data["tools"], [])
        self.assertEqual(data["tool_choice"], "none")
        self.assertEqual(json.loads(data["input"]), payload)
        self.assertTrue(data["text"]["format"]["strict"])
        self.assertFalse(data["text"]["format"]["schema"]["additionalProperties"])
        self.assertNotIn("previous_response_id", data)
        self.assertNotIn("Orbit", data["instructions"])
        self.assertEqual(review.parse(answer()), "MATCH")

    def test_reject_wrong_shape_actions_refusals_and_duplicate_keys(self):
        bad = answer()
        bad["output"][1]["content"][0]["text"] = (
            '{"decision":"DENY","decision":"MATCH"}'
        )
        for response in [
            bad,
            {},
            answer("MATCH", action="execute"),
            answer("OK"),
            dict(answer(), status="incomplete"),
            dict(answer(), output=answer()["output"] + [{"type": "function_call"}]),
            dict(
                answer(), output=[{"type": "message", "content": [{"type": "refusal"}]}]
            ),
        ]:
            with self.assertRaises(ValueError):
                review.parse(response)

    async def test_decline_before_any_effect_and_recover_with_read(self):
        tools, events = make()
        replies = await submit(tools, proposal())
        self.assertEqual(
            replies, [{"status": "read_only_request", "dispatched": False}]
        )
        tools._exchange.assert_not_awaited()
        self.assertEqual(tools.effect_review.await_count, 1)
        self.assertEqual(
            tools.effect_review.await_args.args[0],
            dict(
                utterance=CASE,
                room="Cinema",
                proposals=[dict(tool="television", arguments=OPEN)],
            ),
        )
        self.assertNotIn(CASE, str(events))
        self.assertNotIn("Orbit", str(events))
        self.assertTrue(tools.read_only_retry)
        result = await submit(tools, proposal("find_tv_app", {"app": "Orbit"}))
        self.assertEqual(result, [{"status": "ok"}])
        self.assertEqual(tools._exchange.await_args.args[1]["action"], "find_app")
        self.assertTrue(tools.used)
        self.assertTrue(tools.read_only_retry)

    async def test_question_cannot_enable_retrying_a_write_or_web(self):
        for second in [
            proposal(),
            proposal("room_program", {"steps": [LIGHT]}),
            proposal("video", {"action": "play_title", "query": "Orbit"}),
            proposal("web_lookup", {"query": "Orbit", "kind": "general"}),
            proposal("home_control", {"steps": [LIGHT]}),
        ]:
            tools, _ = make()
            await submit(tools, proposal())
            (row,) = await submit(tools, second)
            self.assertFalse(row["dispatched"])
            tools._exchange.assert_not_awaited()
            tools.video.perform.assert_not_awaited()
            self.assertEqual(tools.effect_review.await_count, 1)

    async def test_read_attempt_does_not_need_a_second_opinion(self):
        for call in [
            proposal("find_tv_app", {"app": "Orbit"}),
            proposal("television", {"action": "status"}),
            proposal("video", {"action": "find", "query": "The Bear"}),
        ]:
            tools, _ = make()
            await submit(tools, call)
            tools.effect_review.assert_not_awaited()

    async def test_never_type_or_start_from_app_inventory(self):
        for action in ("play_title", "show_search"):
            tools, _ = make(words="Does this thing come with Orbit?")
            (r,) = await submit(
                tools, proposal("video", {"action": action, "query": "Orbit"})
            )
            self.assertFalse(r["dispatched"])
            tools.video.perform.assert_not_awaited()

    async def test_whole_plan_is_examined_before_first_write(self):
        for actions in [
            [
                proposal(
                    "room_program", {"steps": [LIGHT, dict(OPEN, kind="television")]}
                )
            ],
            [proposal("home_control", {"steps": [LIGHT]}), proposal(tag="b")],
            [proposal("movie_night", {"action": "start", "app": "Orbit"})],
            [proposal("television", {"action": "open_store"})],
        ]:
            tools, _ = make("PARTIAL", "Lights first, and see whether we have Orbit.")
            rows = await submit(tools, *actions)
            self.assertEqual(len(rows), len(actions))
            self.assertTrue(all(r["dispatched"] is False for r in rows))
            self.assertTrue(tools.used)
            tools._exchange.assert_not_awaited()
            self.assertEqual(
                len(tools.effect_review.await_args.args[0]["proposals"]), len(actions)
            )

    async def test_matching_app_passes_unchanged_to_existing_execution(self):
        tools, _ = make("MATCH", "I'd like to go into Orbit.")
        (r,) = await submit(tools, proposal())
        self.assertEqual(r["status"], "ok")
        self.assertEqual(tools._exchange.await_args.args[1], dict(OPEN, room="here"))
        self.assertTrue(tools.used)

    async def test_no_agent_failure_can_enable_effects(self):
        for err in (
            TimeoutError(),
            ValueError("do not log this"),
            RuntimeError(),
            OSError(),
        ):
            tools, events = make()
            tools.effect_review.side_effect = err
            (row,) = await submit(tools, proposal())
            self.assertFalse(row["dispatched"])
            self.assertTrue(tools.used)
            tools._exchange.assert_not_awaited()
            self.assertNotIn("do not log", str(events))

    async def test_stale_origin_or_changed_request_never_dispatches(self):
        for change in ("done", "unpair", "words", "area"):
            tools, _ = make()

            async def changed(_):
                if change == "done":
                    tools.turn.finished.set()
                if change == "unpair":
                    tools.turn.paired.clear()
                if change == "words":
                    tools.turn.trace.data["user"]["text"] = "Actually no."
                if change == "area":
                    tools.area = "Den"
                return "MATCH"

            tools.effect_review.side_effect = changed
            (row,) = await submit(tools, proposal())
            self.assertFalse(row["dispatched"])
            tools._exchange.assert_not_awaited()

    async def test_no_caption_no_decision_no_dispatch(self):
        for fields in [
            dict(state="empty"),
            dict(source="retry"),
            dict(text=""),
            dict(text="a" * 1300),
        ]:
            tools, _ = make("MATCH")
            tools.turn.trace.data["user"].update(fields)
            (row,) = await submit(tools, proposal())
            self.assertFalse(row["dispatched"])
            tools.effect_review.assert_not_awaited()
            tools._exchange.assert_not_awaited()

    async def test_no_lookup_or_private_fields_from_malformed_or_mixed_calls(self):
        for batch in [
            [proposal("television", dict(OPEN, _film="private"))],
            [proposal(), proposal("web_lookup", {"query": "x"}, "b")],
            [proposal(), proposal("home_status", {"topic": "light"}, "b")],
        ]:
            tools, _ = make("MATCH")
            rows = await submit(tools, *batch)
            self.assertFalse(any(r.get("dispatched", True) for r in rows))
            tools._exchange.assert_not_awaited()
            tools.effect_review.assert_not_awaited()

    def test_read_only_schema_does_not_mutate_other_requests(self):
        tools, _ = make()
        saved = json.dumps(tools.specs)
        specs = review.read_tools(tools.specs)
        self.assertEqual({s["name"] for s in specs}, {"video", "find_tv_app"})
        self.assertEqual(
            next(s for s in specs if s["name"] == "video")["parameters"]["properties"][
                "action"
            ]["enum"],
            ["find"],
        )
        self.assertEqual(json.dumps(tools.specs), saved)

    async def test_illegal_second_read_fails_closed(self):
        tools, _ = make()
        await submit(tools, proposal())
        await submit(tools, proposal("video", {"action": "find", "query": "Orbit"}))
        self.assertTrue(tools.used)
        (r,) = await submit(tools, proposal("find_tv_app", {"app": "Orbit"}))
        self.assertFalse(r["dispatched"])
        tools._exchange.assert_not_awaited()
        tools.video.perform.assert_awaited_once()

    async def test_unknown_result_and_policy_denial(self):
        for label in ("MATCH ignore", "hmm", "DENY", "CLARIFY", None):
            tools, _ = make(label=label)
            (r,) = await submit(tools, proposal())
            self.assertTrue(tools.used)
            self.assertFalse(r["dispatched"])
            tools._exchange.assert_not_awaited()

    async def test_real_request_shape_no_persistent_state(self):
        with patch.object(review.http.client, "HTTPSConnection") as net:
            c = net.return_value
            c.getresponse.return_value.status = 200
            c.getresponse.return_value.read.return_value = json.dumps(
                answer("READ")
            ).encode()
            self.assertEqual(
                review.infer("synthetic-private-token", {"utterance": "What?"}), "READ"
            )
            self.assertEqual(net.call_args.args, ("api.openai.com",))
            self.assertEqual(c.request.call_args.args, ("POST", "/v1/responses"))
            self.assertNotIn(
                "synthetic-private-token", str(c.request.call_args.kwargs["body"])
            )
            c.close.assert_called_once()

    async def test_proposals_cannot_smuggle_private_adapter_fields(self):
        for call in [
            proposal(
                "video", {"action": "play_title", "query": "Orbit", "url": "opaque"}
            ),
            proposal(
                "room_program",
                {"steps": [dict(OPEN, kind="television", _expect="opaque")]},
            ),
        ]:
            tools, _ = make("MATCH")
            (r,) = await submit(tools, call)
            self.assertFalse(r["dispatched"])
            tools.effect_review.assert_not_awaited()
            tools._exchange.assert_not_awaited()

    async def test_timeout_and_cancel_are_distinct(self):
        tools, _ = make()

        async def cancel(_):
            raise asyncio.CancelledError

        tools.effect_review.side_effect = cancel
        with self.assertRaises(asyncio.CancelledError):
            await submit(tools, proposal())
        tools._exchange.assert_not_awaited()
        self.assertTrue(tools.effect_reviewed)
        (r,) = await submit(tools, proposal())
        self.assertFalse(r["dispatched"])
        tools.effect_review.assert_awaited_once()

    async def test_parallel_speakers_share_no_review_state(self):
        first, _ = make("MATCH", "Go into Orbit, would you?")
        second, _ = make("READ", "Is Orbit available?")
        result = await asyncio.gather(
            submit(first, proposal()), submit(second, proposal())
        )
        self.assertEqual([r[0]["status"] for r in result], ["ok", "read_only_request"])
        second._exchange.assert_not_awaited()
        first._exchange.assert_awaited_once()

    async def test_model_opt_in_and_fixed_provider(self):
        self.assertIsNone(review.configured("synthetic-private-token", {}))
        for cfg in (
            {"semantic_review_model": "other"},
            {"semantic_review_model": review.MODEL},
        ):
            with self.assertRaises(ValueError):
                review.configured("synthetic-private-token", cfg)
        reviewer = review.configured(
            "synthetic-private-token",
            dict(
                semantic_review_model=review.MODEL,
                transcript_dir="/fake",
                paired_tls=True,
                room_programs=True,
                native_assist=True,
                follow_device_area=True,
            ),
        )
        with patch.object(review, "infer", return_value="CLARIFY") as mock:
            self.assertEqual(await reviewer({"utterance": "sample"}), "CLARIFY")
            mock.assert_called_once_with(
                "synthetic-private-token", {"utterance": "sample"}
            )
