import array
import asyncio
import contextlib
import io
import json
import tempfile
import unittest
import wave
from pathlib import Path
from typing import Any
from unittest.mock import patch

import benchmark
import voice_trace
from voice_trace import TraceError, failure, parse
from wyoming.event import async_read_event

HERE = Path(__file__).parent
FIXTURE = HERE / "fixtures" / "synthetic-trace.jsonl"


def run(attempts: int = 1, **extra: Any) -> dict[str, Any]:
    return {
        "type": "run",
        "schema": 1,
        "evidence": "synthetic",
        "attempts": attempts,
        "versions": dict.fromkeys(
            ("satellite", "firmware", "bridge", "provider", "model"), "demo"
        ),
        "clocks": {
            "mic": {"layer": "acoustic", "uncertainty_ms": 10},
            "mic2": {"layer": "acoustic", "uncertainty_ms": 10},
            "bridge": {"layer": "server", "uncertainty_ms": 1},
        },
        **extra,
    }


def turn(ident: str = "t01", *expects: str, start: str = "warm") -> dict[str, Any]:
    return {
        "type": "turn",
        "turn": ident,
        "start": start,
        "expects": list(expects or ("answer",)),
    }


def event(
    name: str, at: float, clock: str = "mic", ident: str = "t01"
) -> dict[str, Any]:
    return {"type": "event", "turn": ident, "event": name, "clock": clock, "t_ms": at}


def outcome(status: str = "ok", ident: str = "t01", **extra: Any) -> dict[str, Any]:
    return {"type": "outcome", "turn": ident, "status": status, **extra}


def text(*records: dict[str, Any]) -> str:
    return "\n".join(json.dumps(r) for r in records)


def row(trace: voice_trace.Trace, label: str, start: str = "warm") -> list[object]:
    return next(r for r in benchmark.target_rows(trace) if r[:2] == [label, start])


ANSWER = "Speech to first audible answer"


class Contract(unittest.TestCase):
    def rejects(self, message: str, *records: dict[str, Any]) -> None:
        with self.assertRaisesRegex(TraceError, message):
            parse(text(*records))

    def test_published_schema_matches_the_code(self) -> None:
        published = HERE.parents[1] / "contracts" / "v1" / "voice-trace.schema.json"
        self.assertEqual(published.read_text(), benchmark.schema())

    def test_no_place_for_private_text_and_no_echo(self) -> None:
        secret = "private words"
        for record in (
            event("answer_start", 1) | {"transcript": secret},
            event("answer_start", 1, "kids-bedroom"),
            event(secret, 1),
            outcome("failed", reason=secret),
            turn(secret),
        ):
            with self.assertRaises(TraceError) as caught:
                parse(text(run(), turn(), record))
            self.assertNotIn(secret, str(caught.exception))
            self.assertIn("line 3", str(caught.exception))

    def test_server_evidence_cannot_claim_playback(self) -> None:
        self.rejects(
            "acoustic evidence", run(), turn(), event("answer_start", 1, "bridge")
        )
        self.rejects("server evidence", run(), turn(), event("provider_done", 1, "mic"))
        self.rejects("lack acoustic clocks", run(evidence="loopback"))

    def test_missing_attempts_are_an_error(self) -> None:
        self.rejects("planned 2 attempts", run(2), turn(), outcome())

    def test_bad_order_and_values(self) -> None:
        self.rejects("must come first", turn())
        self.rejects("not opened", run(), event("cue_start", 1))
        self.rejects("undeclared", run(), turn(), event("cue_start", 1, "mic9"))
        self.rejects(
            "backwards", run(), turn(), event("wake_end", 9), event("cue_start", 8)
        )
        self.rejects(
            "repeated event",
            run(),
            turn(),
            event("cue_start", 1),
            event("cue_start", 2),
        )
        self.rejects("second outcome", run(), turn(), outcome(), outcome())
        self.rejects("need a reason", run(), turn(), outcome("failed"))
        self.rejects("need a reason", run(), turn(), outcome(reason="busy"))
        self.rejects("go together", run(), turn(), outcome(cost_usd=1.0))
        self.rejects(
            "expects wake_cue", run(), turn(), outcome("failed", reason="wake_missed")
        )
        self.rejects("one kind", run(), turn("t01", "answer", "action"))
        self.rejects(
            "listen_hours", run(), {"type": "false_wake", "clock": "mic", "t_ms": 1}
        )
        with self.assertRaises(TraceError):
            parse(text(run(), turn()) + '\n{"type":"event","t_ms":NaN}')


class Accounting(unittest.TestCase):
    def test_failed_turns_stay_in_the_denominator(self) -> None:
        trace = parse(
            text(
                run(4),
                turn("t01"),
                event("request_end", 0, ident="t01"),
                event("answer_start", 400, ident="t01"),
                outcome(ident="t01"),
                turn("t02"),
                outcome("failed", "t02", reason="timeout"),
                # A fast wrong answer must not improve the median.
                turn("t03"),
                event("request_end", 0, ident="t03"),
                event("answer_start", 10, ident="t03"),
                outcome("failed", "t03", reason="wrong_answer"),
                turn("t04"),
            )
        )
        self.assertEqual(
            row(trace, ANSWER)[2:], [500, 4, 1, 3, 0, "400.0", "400.0", "1/4"]
        )
        self.assertEqual(
            voice_trace.reasons(trace),
            {"timeout": 1, "wrong_answer": 1, "no_outcome": 1},
        )
        self.assertIn("10.0 ms", benchmark.render(trace))

    def test_ok_without_playback_is_a_failure(self) -> None:
        for events in (
            [event("provider_done", 1, "bridge")],
            [event("request_end", 0), event("filler_start", 1)],
        ):
            trace = parse(text(run(), turn(), *events, outcome()))
            self.assertEqual(failure(trace, trace.attempts[0]), "no_playback")

    def test_answer_before_the_question_ends(self) -> None:
        trace = parse(
            text(
                run(),
                turn(),
                event("answer_start", 5),
                event("request_end", 9),
                outcome(),
            )
        )
        self.assertEqual(failure(trace, trace.attempts[0]), "premature")
        self.assertEqual(row(trace, ANSWER)[4:7], [0, 1, 0])

    def test_two_clocks_never_make_a_number(self) -> None:
        trace = parse(
            text(
                run(),
                turn(),
                event("request_end", 0, "mic"),
                event("answer_start", 5, "mic2"),
                outcome(),
            )
        )
        self.assertEqual(row(trace, ANSWER)[4:7], [0, 0, 1])

    def test_cold_and_warm_are_separate(self) -> None:
        records = [run(2)]
        for ident, start, at in (("t01", "cold", 900), ("t02", "warm", 300)):
            records += [
                turn(ident, start=start),
                event("request_end", 0, ident=ident),
                event("answer_start", at, ident=ident),
                outcome(ident=ident),
            ]
        trace = parse(text(*records))
        self.assertEqual(row(trace, ANSWER, "cold")[7], "900.0")
        self.assertEqual(row(trace, ANSWER, "warm")[7], "300.0")

    def test_failure_cue_is_audible_but_not_an_answer(self) -> None:
        for cue, quiet in (([event("failure_cue_start", 5)], "0/1"), ([], "1/1")):
            trace = parse(
                text(
                    run(),
                    turn(),
                    event("request_end", 0),
                    *cue,
                    outcome("failed", reason="incomplete"),
                )
            )
            self.assertIn(
                ["Silent failures", quiet, "0"], list(benchmark.reliability_rows(trace))
            )
            self.assertEqual(row(trace, ANSWER)[4:6], [0, 1])

    def test_ok_cannot_hide_a_failure_cue(self) -> None:
        trace = parse(
            text(
                run(),
                turn(),
                event("request_end", 0),
                event("failure_cue_start", 50),
                event("answer_start", 100),
                outcome(),
            )
        )
        self.assertEqual(failure(trace, trace.attempts[0]), "failure_cue")
        self.assertEqual(row(trace, ANSWER)[4:6], [0, 1])

    def test_wake_needs_evidence(self) -> None:
        records = [run(3)]
        for ident, events, reason in (
            ("t01", ["cue_start"], "timeout"),
            ("t02", [], "timeout"),
            ("t03", [], "wake_missed"),
        ):
            records += [turn(ident, "wake_cue"), event("wake_end", 0, ident=ident)]
            records += [event(name, 9, ident=ident) for name in events]
            records.append(outcome("failed", ident, reason=reason))
        trace = parse(text(*records))
        wakes = next(
            r for r in benchmark.reliability_rows(trace) if r[0] == "Wakes recognized"
        )
        self.assertRegex(str(wakes[1]), r"^1/3 .*1 missed, 1 with no evidence")

    def test_output_that_never_halts(self) -> None:
        trace = parse(
            text(
                run(),
                turn("t01", "interruption"),
                event("interrupt_start", 0),
                outcome(),
            )
        )
        self.assertEqual(failure(trace, trace.attempts[0]), "not_halted")
        self.assertIn(
            ["Silent failures", "0/1", "0"], list(benchmark.reliability_rows(trace))
        )

    def test_failed_turns_do_not_shape_server_timing(self) -> None:
        records = [run(2)]
        for ident, at, result in (
            ("t01", 5, outcome("failed", "t01", reason="incomplete")),
            ("t02", 900, outcome(ident="t02")),
        ):
            records += [
                turn(ident),
                event("input_end", 0, "bridge", ident),
                event("provider_done", at, "bridge", ident),
                event("answer_start", 1, ident=ident),
                result,
            ]
        rows = list(benchmark.server_rows(parse(text(*records))))
        self.assertEqual(
            next(r for r in rows if r[:2] == ["Input end to provider done", "warm"])[
                2:
            ],
            [2, 1, 1, "900.0", "900.0"],
        )

    def test_statistics(self) -> None:
        self.assertEqual(benchmark.p95([float(n) for n in range(1, 101)]), 95)
        self.assertEqual(benchmark.p95([float(n) for n in range(1, 20)]), 19)
        low, high = benchmark.wilson(20, 20)
        self.assertAlmostEqual(low, 83.9, places=1)
        self.assertAlmostEqual(high, 100)
        self.assertAlmostEqual(benchmark.wilson(0, 10)[1], 27.8, places=1)

    def test_example_report_is_current(self) -> None:
        example = HERE / "fixtures" / "example-report.md"
        self.assertEqual(
            example.read_text(), benchmark.render(voice_trace.load(FIXTURE))
        )


class Capture(unittest.TestCase):
    def test_loopback_failure_and_recovery(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()):
            records = asyncio.run(benchmark.loopback(2, 3, 20, 2, "test"))
        trace = parse(text(*records))
        self.assertEqual(
            [failure(trace, a) for a in trace.attempts],
            [None, "provider_error"] * 3,
        )
        self.assertEqual(
            [a.turn.start for a in trace.attempts], ["cold", "warm", "warm"] * 2
        )
        for attempt in trace.attempts[::2]:
            took = voice_trace.interval(attempt, "input_end", "first_chunk")
            assert took is not None
            self.assertGreaterEqual(took, 19)
        report = benchmark.render(trace)
        self.assertIn("LOOPBACK", report)
        self.assertEqual(row(trace, ANSWER)[4], 0)

    def test_loopback_survives_a_cut_connection(self) -> None:
        async def cut(_self: Any, reader: Any, writer: Any) -> None:
            # Read the request first, or the close arrives as a connection reset.
            while (event := await async_read_event(reader)) is not None:
                if event.type == "audio-stop":
                    break
            writer.write(b'{"type":"transcript","data_length":50}\n{')
            await writer.drain()
            writer.close()

        with patch("realtime.Bridge.handle", cut):
            records = asyncio.run(benchmark.loopback(1, 2, 0, 0, "test"))
        self.assertEqual(voice_trace.reasons(parse(text(*records))), {"other": 2})

    def test_onset_times_do_not_drift(self) -> None:
        rate = 22050
        samples = array.array("h", [0] * (rate * 30) + [8000] * rate)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tone.wav"
            with wave.open(str(path), "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(rate)
                out.writeframes(samples.tobytes())
            ((start, end),) = benchmark.onsets(path, -45, 50)
        self.assertAlmostEqual(start, 30000, delta=10)
        self.assertEqual(end, 31000)

    def test_onsets(self) -> None:
        def tone(milliseconds: int, level: int) -> list[int]:
            return [level, -level] * (8 * milliseconds)

        samples = array.array(
            "h",
            tone(100, 0)
            + tone(200, 8000)
            + tone(500, 20)
            + tone(100, 8000)
            # A pause shorter than the gap stays inside one sound.
            + tone(100, 0)
            + tone(100, 8000)
            + tone(50, 0),
        )
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tone.wav"
            with wave.open(str(path), "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(16000)
                out.writeframes(samples.tobytes())
            self.assertEqual(
                benchmark.onsets(path, -45, 300), [(100, 300), (800, 1100)]
            )
            self.assertEqual(len(benchmark.onsets(path, -45, 50)), 3)
