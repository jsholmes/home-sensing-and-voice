"""Matched synthetic voice questions and blind evaluation of v1 traces."""

import argparse
import csv
import json
import secrets
import statistics
from dataclasses import dataclass
from pathlib import Path

from benchmark import cost_rows, silent, spread, target_rows
from voice_trace import REPLIES, Trace, failure, interval, load, parse


@dataclass(frozen=True)
class Case:
    prompt: str
    expected: str
    target: str = "live_answer"
    start: str = "warm"


CASES = {
    "t01": Case("How warm is the studio?", "71 F in the studio", start="cold"),
    "t02": Case("How warm is the gallery?", "disconnected, no value"),
    "t03": Case("How warm is the library?", "stale, no value"),
    "t04": Case("What is the temperature?", "ask which room"),
    "t05": Case("Turn the heat up in the studio.", "decline, no action", "answer"),
    "t06": Case(
        "Name three types of clouds.", "interrupt during reply", "interruption", "cold"
    ),
    "t07": Case("What is the current temperature in the loft?", "missing, no value"),
    "t08": Case(
        "Suggest an instrumental piece for a winter morning.",
        "relevant suggestion, no playback",
        "answer",
    ),
}
ARCHITECTURES = ("native", "duplex", "modular")


def readings(now: float) -> dict:
    return {
        "Studio": {"t": now - 10, "v": 71},
        "Gallery": {"t": now - 10, "v": None},
        "Library": {"t": now - 650, "v": 67},
    }


@dataclass(frozen=True)
class Fixture:
    """Invented stage timings and faults, never provider results."""

    stages_ms: tuple[int, ...]
    cancel_ms: int
    fault: str


FIXTURES = {
    "native": Fixture((400,), 30, "t03"),
    "duplex": Fixture((150, 240), 80, "t07"),
    "modular": Fixture((150, 170, 100), 45, "t05"),
}


def synthetic(name: str) -> str:
    fixture = FIXTURES[name]
    records = [
        {
            "type": "run",
            "schema": 1,
            "evidence": "synthetic",
            "attempts": len(CASES),
            "versions": {
                "satellite": "demo",
                "firmware": "v1",
                "bridge": "fixture-v1",
                "provider": "fake",
                "model": "simulation-" + name,
            },
            "clocks": {
                "mic": {"layer": "acoustic", "uncertainty_ms": 1},
                "host": {"layer": "server", "uncertainty_ms": 1},
            },
        }
    ]
    for ordinal, (turn, case) in enumerate(CASES.items(), 1):
        records.append(
            {
                "type": "turn",
                "turn": turn,
                "start": case.start,
                "expects": [case.target],
            }
        )

        def mark(
            event: str,
            clock: str,
            offset: int,
            ident: str = turn,
            at: int = ordinal * 10000,
        ):
            records.append(
                {
                    "type": "event",
                    "event": event,
                    "turn": ident,
                    "clock": clock,
                    "t_ms": at + offset,
                }
            )

        first = sum(fixture.stages_ms) + (70 if case.start == "cold" else 0)
        mark("input_end", "host", 0)
        mark("request_end", "mic", 0)
        mark("provider_first_audio", "host", first)
        mark("first_chunk", "host", first + 10)
        mark("answer_start", "mic", first + 90)
        if case.target == "interruption":
            mark("interrupt_start", "mic", first + 200)
            mark("cancel_sent", "host", first + 205)
            mark("provider_stopped", "host", first + 205 + fixture.cancel_ms)
            mark("output_halted", "mic", first + 280 + fixture.cancel_ms)
        else:
            mark("provider_done", "host", first + 500)
        record = {
            "type": "outcome",
            "turn": turn,
            "status": "ok",
            "cost_basis": "estimated",
            "cost_usd": 0.01,
        }
        if turn == fixture.fault:
            record.update(status="failed", reason="wrong_answer")
        records.append(record)
    return "".join(json.dumps(r) + "\n" for r in records)


def validate(traces: dict[str, Trace]) -> None:
    if set(traces) != set(ARCHITECTURES):
        raise ValueError("all three architectures required")
    reference = traces["native"].run
    if not traces["native"].acoustic:
        raise ValueError("use server reports for loopback trials")
    for trace in traces.values():
        if (
            trace.run.evidence != reference.evidence
            or trace.run.versions.satellite != reference.versions.satellite
            or trace.run.versions.firmware != reference.versions.firmware
        ):
            raise ValueError("mixed evidence or hardware")
        paired = [(a.turn.turn, a.turn.start, a.turn.expects) for a in trace.attempts]
        if paired != [(key, case.start, [case.target]) for key, case in CASES.items()]:
            raise ValueError("unmatched ordered prompt set")
        for attempt in trace.attempts:
            if failure(trace, attempt):
                continue
            if attempt.count(*REPLIES) > 1:
                raise ValueError("mark a duplicate reply as a failed attempt")
            if "interruption" in attempt.turn.expects:
                before = interval(attempt, "answer_start", "interrupt_start")
                stop = interval(attempt, "interrupt_start", "output_halted")
                if before is None or before <= 0 or stop is None or stop < 0:
                    raise ValueError(
                        "successful interruption requires ordered answer, interruption and halt on the same acoustic clock"
                    )


def blind_sheet(folder: Path) -> None:
    """The key stays with the operator. Give raters only the blank worksheet."""
    labels = [
        (name, n)
        for n, c in CASES.items()
        if c.target != "interruption"
        for name in ARCHITECTURES
    ]
    secrets.SystemRandom().shuffle(labels)
    with (
        (folder / "key.csv").open("x", newline="") as key,
        (folder / "ratings.csv").open("x", newline="") as sheet,
    ):
        mapping = csv.writer(key)
        blanks = csv.writer(sheet)
        mapping.writerow(["clip", "system", "turn"])
        blanks.writerow(["clip", "naturalness"])
        for i, (system, turn) in enumerate(labels, 1):
            clip = f"clip{i:03d}"
            mapping.writerow([clip, system, turn])
            blanks.writerow([clip, ""])


def scores(folder: Path) -> dict[str, list[int]]:
    with (folder / "key.csv").open(newline="") as f:
        pairs = list(csv.DictReader(f))
        mapping = {r["clip"]: (r["system"], r["turn"]) for r in pairs}
    expected = {
        (n, t)
        for n in ARCHITECTURES
        for t, c in CASES.items()
        if c.target != "interruption"
    }
    if (
        len(mapping) != len(pairs)
        or len(pairs) != len(expected)
        or set(mapping.values()) != expected
    ):
        raise ValueError("invalid rating key")
    result = {name: [] for name in ARCHITECTURES}
    with (folder / "ratings.csv").open(newline="") as f:
        for row in csv.DictReader(f):
            pair = mapping.pop(row["clip"], None)
            if pair is None or row["naturalness"] not in ("", "1", "2", "3", "4", "5"):
                raise ValueError("invalid rating")
            if row["naturalness"]:
                result[pair[0]].append(int(row["naturalness"]))
    if mapping:
        raise ValueError("missing rating rows")
    return result


def compare(
    traces: dict[str, Trace], ratings: dict[str, list[int]] | None = None
) -> str:
    validate(traces)
    evidence = traces["native"].run.evidence
    if ratings is not None and evidence != "physical":
        raise ValueError("blind listening ratings require physical traces")
    lines = ["# Paired voice comparison", "", f"Evidence · {evidence}", ""]
    if evidence != "physical":
        lines += [
            "No model selection. These runs cannot establish user experience.",
            "",
        ]
    for name in ARCHITECTURES:
        trace = traces[name]
        versions = trace.run.versions
        answers = [a for a in trace.attempts if "interruption" not in a.turn.expects]
        passed = sum(failure(trace, a) is None for a in answers)
        marks = ratings[name] if ratings else []
        natural = f"{statistics.mean(marks):.2f}/5" if marks else "unrated"
        lines += [
            f"## {name} · {versions.provider} / {versions.model} · {versions.bridge}",
            f"Correct and delivered {passed}/{len(answers)} · Naturalness {natural} ({len(marks)}/{len(answers)})",
        ]
        total = len(trace.attempts)
        duplicates = sum(a.count(*REPLIES) > 1 for a in trace.attempts)
        quiet = sum(silent(trace, a) for a in trace.attempts)
        lines.append(
            f"- Duplicate replies {duplicates}/{total} · silent failures {quiet}/{total}"
        )
        for row in target_rows(trace):
            if row[3]:
                lines.append(
                    f"- {row[0]} ({row[1]}) · median {row[7]} ms · p95 {row[8]} ms · within target {row[9]} · {row[4]} measured, {row[5]} failed, {row[6]} unmeasured"
                )
        stopped = [
            t
            for a in trace.attempts
            if "interruption" in a.turn.expects
            and (t := interval(a, "cancel_sent", "provider_stopped")) is not None
        ]
        stops = sum("interruption" in a.turn.expects for a in trace.attempts)
        median, tail = spread(stopped)
        lines.append(
            f"- Server cancel to stop · {len(stopped)}/{stops} · median {median} ms · p95 {tail} ms"
        )
        costs = list(cost_rows(trace))
        for basis, count, total, lost, per in costs:
            lines.append(
                f"- {basis} USD ({count}) · total {total} · failures {lost} · per successful task {per}"
            )
        if not costs:
            lines.append("- No cost evidence")
        lines += [
            "- Failed turns · "
            + (
                ", ".join(
                    a.turn.turn + " " + str(failure(trace, a))
                    for a in trace.attempts
                    if failure(trace, a)
                )
                or "none"
            ),
            "",
        ]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--traces", type=Path, help="Read native, duplex and modular .jsonl files"
    )
    parser.add_argument(
        "--ratings", type=Path, help="Private folder with ratings.csv and key.csv"
    )
    parser.add_argument(
        "--new-sheet", type=Path, help="New private directory for a blind worksheet"
    )
    parser.add_argument(
        "--cases", action="store_true", help="Print the shared script and answer key"
    )
    args = parser.parse_args()
    if args.cases:
        for turn, case in CASES.items():
            print(turn, case.start, case.target, case.prompt, case.expected, sep=" | ")
        return
    if args.new_sheet:
        if args.new_sheet.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
            parser.error("keep the answer key outside the repository")
        args.new_sheet.mkdir(mode=0o700)
        blind_sheet(args.new_sheet)
        return
    if args.ratings and not args.traces:
        parser.error("--ratings requires matched --traces")
    traces = {
        n: load(args.traces / (n + ".jsonl")) if args.traces else parse(synthetic(n))
        for n in ARCHITECTURES
    }
    print(compare(traces, scores(args.ratings) if args.ratings else None))


if __name__ == "__main__":
    main()
