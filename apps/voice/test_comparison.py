"""Paired, synthetic comparison. No paid execution."""

import json
import sqlite3
import tempfile
import unittest
import wave
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from comparison import ARCHITECTURES, blind_sheet, compare, readings, scores, synthetic
from facts import lookup_fact
from paid_trial import RESERVE_CENTS, Meter, read_question, reserve, run
from voice_trace import TraceError, parse


class CancellationEvents(unittest.TestCase):
    def trace(self, events):
        rows = [
            {
                "type": "run",
                "schema": 1,
                "evidence": "synthetic",
                "attempts": 1,
                "versions": dict.fromkeys(
                    ("satellite", "firmware", "bridge", "provider", "model"), "fake"
                ),
                "clocks": {
                    key: {"layer": layer, "uncertainty_ms": 1}
                    for key, layer in (("mic", "acoustic"), ("host", "server"))
                },
            },
            {
                "type": "turn",
                "turn": "t01",
                "start": "warm",
                "expects": ["interruption"],
            },
        ]
        for i, (event, clock) in enumerate(events):
            rows.append(
                {
                    "type": "event",
                    "event": event,
                    "clock": clock,
                    "turn": "t01",
                    "t_ms": float(i),
                }
            )
        return parse("\n".join(json.dumps(r) for r in rows))

    def test_cancel_is_server_evidence_only(self):
        self.trace([("cancel_sent", "host"), ("provider_stopped", "host")])
        for events in [
            [("cancel_sent", "mic")],
            [("provider_stopped", "host")],
            [("provider_stopped", "host"), ("cancel_sent", "host")],
        ]:
            with self.subTest(events=events), self.assertRaises(TraceError):
                self.trace(events)


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.traces = {n: parse(synthetic(n)) for n in ARCHITECTURES}

    def test_failures_cost_money_and_unrated_stays_unknown(self):
        result = compare(self.traces)
        self.assertIn("No model selection", result)
        self.assertEqual(result.count("6/7"), 3)
        self.assertEqual(result.count("unrated (0/7)"), 3)
        self.assertEqual(result.count("per successful task 0.011429"), 3)
        self.assertIn("t03 wrong_answer", result)

    def test_no_mismatched_cases_or_hardware(self):
        for old, new in [
            ("t01", "t39"),
            ("cold", "warm"),
            ('"firmware": "v1"', '"firmware": "v2"'),
            ('"evidence": "synthetic"', '"evidence": "physical"'),
        ]:
            with self.subTest(change=new), self.assertRaises(ValueError):
                compare(
                    self.traces
                    | {"native": parse(synthetic("native").replace(old, new))}
                )

    def test_order_is_part_of_a_paired_plan(self):
        attempts = self.traces["duplex"].attempts
        attempts[0], attempts[1] = attempts[1], attempts[0]
        with self.assertRaisesRegex(ValueError, "ordered"):
            compare(self.traces)

    def test_a_second_reply_cannot_be_scored_as_success(self):
        candidate = self.traces["native"].attempts[0]
        candidate.events.append(candidate.first("answer_start"))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            compare(self.traces)
        candidate.outcome = candidate.outcome.model_copy(
            update={"status": "failed", "reason": "other"}
        )
        report = compare(self.traces)
        self.assertIn("Duplicate replies 1/8", report)
        self.assertIn("Correct and delivered 5/7", report)
        self.assertIn("per successful task 0.013333", report)

    def test_stop_requires_evidence_of_speech_and_interruption(self):
        case = self.traces["native"].attempts[5]
        all_events = case.events
        for missing in ("answer_start", "interrupt_start"):
            case.events = [e for e in all_events if e.event != missing]
            with self.assertRaisesRegex(ValueError, "interruption"):
                compare(self.traces)

    def test_silent_and_unmeasured_turns_are_visible(self):
        case = self.traces["native"].attempts[2]
        case.events = []
        result = compare(self.traces)
        self.assertIn("silent failures 1/8", result)
        self.assertIn("measured", result)
        self.assertIn("unmeasured", result)

    def test_personal_ratings_cannot_attach_to_synthetic_evidence(self):
        with self.assertRaisesRegex(ValueError, "physical"):
            compare(self.traces, {n: [5] for n in ARCHITECTURES})

        # Exercise the accepted shape with invented records, never real scores.
        for trace in self.traces.values():
            trace.run = trace.run.model_copy(update={"evidence": "physical"})
        report = compare(self.traces, {n: [5] for n in ARCHITECTURES})
        self.assertEqual(report.count("Naturalness 5.00/5 (1/7)"), 3)

    def test_reading_key_and_unavailable_cases(self):
        rooms = readings(777)
        for name, expected in [
            ("studio", "ok"),
            ("gallery", "disconnected"),
            ("library", "stale"),
            ("", "ambiguous"),
            ("loft", "missing"),
        ]:
            self.assertEqual(
                lookup_fact(
                    rooms, {"kind": "temperature", "room": name}, now=777
                ).status,
                expected,
            )

    def test_blind_sheet_is_separate_and_validated(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        blind_sheet(folder)
        sheet = folder / "ratings.csv"
        contents = sheet.read_text()
        self.assertNotIn("native", contents)
        self.assertEqual(scores(folder), {name: [] for name in ARCHITECTURES})
        sheet.write_text(contents.replace(",\n", ",4\n"))
        self.assertEqual(scores(folder)["native"], [4] * 7)
        sheet.write_text(contents.replace(",\n", ",6\n"))
        with self.assertRaises(ValueError):
            scores(folder)


class SpendingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch.dict(
                "os.environ", {"OPENAI_API_KEY": "unused-placeholder"}, clear=True
            )
        )
        self.mock = self.enterContext(patch("paid_trial.session"))
        self.ws = self.mock.return_value.__aenter__.return_value

    async def test_insufficient_budget_or_consent_prevents_network_calls(self):
        for cents, approve in [
            (0, True),
            (RESERVE_CENTS - 1, True),
            (RESERVE_CENTS, False),
        ]:
            with self.subTest(cents=cents), self.assertRaises(ValueError):
                await run(self.root, "t01", bytes(4800), cents, approved=approve)
        self.mock.assert_not_called()

    async def test_cannot_retry_after_failed_connection_using_same_reservation(self):
        self.mock.return_value.__aenter__.side_effect = OSError()
        with self.assertRaises(OSError):
            await run(self.root, "t02", bytes(4800), RESERVE_CENTS, approved=True)
        for cap in (RESERVE_CENTS, RESERVE_CENTS * 2):
            with self.assertRaises(ValueError):
                await run(self.root, "t02", bytes(4800), cap, approved=True)
        self.mock.assert_called_once()

    async def test_success_uses_synthetic_wav_and_token_evidence(self):
        self.ws.recv.side_effect = [
            '{"type":"response.output_audio.delta","delta":"AQI="}',
            '{"type":"response.done","response":{"status":"completed","usage":{"input_tokens":100,"output_tokens":10}}}',
        ]
        report = await run(self.root, "t01", bytes(4800), RESERVE_CENTS, approved=True)
        self.assertEqual(report["estimated_upper_micro_usd"], 3840)
        with wave.open(str(self.root / report["answer"])) as wav:
            self.assertEqual(wav.readframes(1), b"\x01\x02")
        with self.assertRaises(ValueError):
            read_question(self.root / report["answer"])

    async def test_paid_adapter_distinguishes_setup_preamble_and_answer_in_mock(self):
        call = {
            "type": "function_call",
            "name": "lookup_fact",
            "call_id": "test-private",
            "status": "completed",
            "arguments": json.dumps({"kind": "temperature", "room": "Studio"}),
        }
        usage = {"input_tokens": 10, "output_tokens": 5}
        delta = {"type": "response.output_audio.delta", "delta": "AQI="}

        def done(output):
            return {
                "type": "response.done",
                "response": {"status": "completed", "usage": usage, "output": output},
            }

        self.ws.recv.side_effect = [
            json.dumps(item) for item in (delta, done([call]), delta, done([]))
        ]
        report = await run(self.root, "t01", bytes(4800), RESERVE_CENTS, approved=True)
        self.assertEqual(report["requests"], 2)
        self.assertEqual(report["estimated_upper_micro_usd"], 1280)
        self.assertLessEqual(
            report["server_ms"]["session_ready"], report["server_ms"]["first_delta"]
        )
        self.assertLessEqual(
            report["server_ms"]["first_delta"],
            report["server_ms"]["after_lookup_delta"],
        )
        self.assertLessEqual(
            report["server_ms"]["validated"], report["response_complete_ms"]
        )
        self.assertNotIn("test-private", json.dumps(report))
        self.assertNotIn("Studio", json.dumps(report))

    async def test_meter_limits_response_rounds(self):
        meter = Meter(self.ws)
        for _ in range(2):
            await meter.send('{"type":"response.create"}')
        with self.assertRaises(ValueError):
            await meter.send('{"type":"response.create"}')
        self.assertEqual(self.ws.send.await_count, 2)
        self.assertIsNone(meter.estimate())

    async def test_concurrent_attempts_share_the_same_ledger(self):
        path = self.root / "ledger.sqlite"

        def try_reserve():
            with closing(sqlite3.connect(path)) as db:
                try:
                    return reserve(db, "t01", RESERVE_CENTS, approved=True)
                except ValueError:
                    return None

        with ThreadPoolExecutor(max_workers=4) as pool:
            attempts = list(pool.map(lambda _: try_reserve(), range(4)))
        self.assertEqual(attempts.count(1), 1)
        self.assertEqual(attempts.count(None), 3)
