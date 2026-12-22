"""Replay voice traces into reports, and make traces without cloud or hardware."""

import argparse
import array
import asyncio
import contextlib
import json
import math
import secrets
import statistics
import sys
import time
import wave
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

from pydantic import ValidationError
from voice_trace import (
    ADAPTER,
    REPLIES,
    TARGETS,
    Attempt,
    Trace,
    TraceError,
    failure,
    interval,
    load,
    reasons,
)
from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.client import AsyncTcpClient
from wyoming.error import Error
from wyoming.handle import Handled
from wyoming.tts import Synthesize

BANNER = {
    "synthetic": "SYNTHETIC. Invented numbers that exercise the report. Not a measurement of any device.",
    "loopback": "LOOPBACK. Real bridge, fake provider, no microphone or speaker. A successful turn returned the provider's exact audio to the client. Nobody heard it.",
    "physical": "PHYSICAL. Playback times come from a recording of the room.",
}
SERVER_INTERVALS = (
    ("Input end to provider first audio", "provider_first_audio"),
    ("Input end to provider done", "provider_done"),
    ("Input end to first chunk at the client", "first_chunk"),
)


def p95(values: list[float]) -> float:
    """Nearest rank. Below 20 samples this is the maximum."""
    return sorted(values)[math.ceil(0.95 * len(values)) - 1]


def wilson(good: int, total: int) -> tuple[float, float]:
    """95% interval for a proportion, in percent."""
    z, p = 1.96, good / total
    middle = p + z * z / (2 * total)
    spread = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total))
    scale = 100 / (1 + z * z / total)
    return max(0.0, (middle - spread) * scale), min(100.0, (middle + spread) * scale)


def share(good: int, total: int) -> str:
    if not total:
        return "not exercised"
    low, high = wilson(good, total)
    return f"{good}/{total} ({100 * good / total:.2f}%, 95% CI {low:.1f} to {high:.1f})"


def ms(value: float | None) -> str:
    return "—" if value is None else f"{value:.1f}"


def table(head: str, rows: Iterable[Iterable[object]]) -> list[str]:
    columns = head.split("|")
    return [
        "| " + " | ".join(columns) + " |",
        "|" + "---|" * len(columns),
        *("| " + " | ".join(str(c) for c in row) + " |" for row in rows),
        "",
    ]


def spread(values: list[float]) -> tuple[str, str]:
    if not values:
        return "—", "—"
    return ms(statistics.median(values)), ms(p95(values))


def target_rows(trace: Trace) -> Iterator[list[object]]:
    for target, (label, start, end, goal) in TARGETS.items():
        for state in ("cold", "warm"):
            wanted = [
                a
                for a in trace.attempts
                if a.turn.start == state and target in a.turn.expects
            ]
            if not wanted:
                continue
            measured: list[float] = []
            failed = 0
            for attempt in wanted:
                value = interval(attempt, start, end)
                broken = failure(trace, attempt)
                # A failed turn's reply is not an answer. A cue or a halt that was
                # heard stays valid even if the answer later failed.
                counts = target in ("wake_cue", "interruption") or not broken
                if value is not None and value >= 0 and counts:
                    measured.append(value)
                elif broken:
                    failed += 1
            within = sum(v <= goal for v in measured)
            yield [
                label,
                state,
                goal,
                len(wanted),
                len(measured),
                failed,
                len(wanted) - len(measured) - failed,
                *spread(measured),
                f"{within}/{len(wanted)}" if trace.acoustic else "not measured",
            ]


def unexercised(trace: Trace) -> str:
    missing = [
        f"{label.lower()} ({state})"
        for target, (label, *_) in TARGETS.items()
        for state in ("cold", "warm")
        if not any(
            a.turn.start == state and target in a.turn.expects for a in trace.attempts
        )
    ]
    return "Not exercised: " + ("; ".join(missing) or "none") + "."


def audible(trace: Trace, attempt: Attempt) -> bool:
    """Something answered the person. Output that never halted was still heard."""
    return failure(trace, attempt) == "not_halted" or bool(
        attempt.count(*REPLIES, "failure_cue_start")
    )


def silent(trace: Trace, attempt: Attempt) -> bool:
    """Failed with nothing audible. A missed wake is counted on its own row."""
    return failure(trace, attempt) not in (None, "wake_missed") and not audible(
        trace, attempt
    )


def woke(attempt: Attempt) -> bool:
    """Any sound from the satellite shows that it woke."""
    return bool(
        attempt.count("cue_start", "filler_start", "failure_cue_start", *REPLIES)
    )


def reliability_rows(trace: Trace) -> Iterator[list[object]]:
    for state in ("cold", "warm"):
        group = [a for a in trace.attempts if a.turn.start == state]
        good = sum(failure(trace, a) is None for a in group)
        yield [f"Successful turns, {state}", share(good, len(group)), "≥ 99%"]
    if not trace.acoustic:
        for name, goal in (
            ("Wakes recognized", "≥ 95%"),
            ("False wakes", "< 1 per device-day"),
            ("Silent failures", "0"),
            ("Turns with more than one reply", "0"),
        ):
            yield [name, "not measured", goal]
        return
    wakes = [a for a in trace.attempts if "wake_cue" in a.turn.expects]
    heard = sum(woke(a) for a in wakes)
    missed = sum(failure(trace, a) == "wake_missed" for a in wakes)
    result = share(heard, len(wakes))
    if unclear := len(wakes) - heard - missed:
        result += f"; {missed} missed, {unclear} with no evidence either way"
    yield ["Wakes recognized", result, "≥ 95%"]
    hours = trace.run.listen_hours
    yield [
        "False wakes",
        f"{trace.false_wakes} in {hours:g} h ({trace.false_wakes * 24 / hours:.1f} per device-day)"
        if hours
        else "not measured",
        "< 1 per device-day",
    ]
    total = len(trace.attempts)
    quiet = sum(silent(trace, a) for a in trace.attempts)
    doubled = sum(a.count(*REPLIES) > 1 for a in trace.attempts)
    yield ["Silent failures", f"{quiet}/{total}", "0"]
    yield ["Turns with more than one reply", f"{doubled}/{total}", "0"]


def server_rows(trace: Trace) -> Iterator[list[object]]:
    for label, end in SERVER_INTERVALS:
        for state in ("cold", "warm"):
            group = [a for a in trace.attempts if a.turn.start == state]
            good = [a for a in group if failure(trace, a) is None]
            found = [interval(a, "input_end", end) for a in good]
            values = [v for v in found if v is not None and v >= 0]
            yield [
                label,
                state,
                len(group),
                len(group) - len(good),
                len(values),
                *spread(values),
            ]


def failure_rows(trace: Trace) -> Iterator[list[object]]:
    for a in trace.attempts:
        if reason := failure(trace, a):
            seen = [
                f"{TARGETS[t][0].lower()} {ms(value)} ms"
                for t in a.turn.expects
                if (value := interval(a, *TARGETS[t][1:3])) is not None
            ]
            heard = "yes" if audible(trace, a) else "no"
            yield [
                a.turn.turn,
                a.turn.start,
                reason,
                heard if trace.acoustic else "not measured",
                "; ".join(seen) or "—",
            ]


def cost_rows(trace: Trace) -> Iterator[list[object]]:
    good = sum(failure(trace, a) is None for a in trace.attempts)
    for basis in ("observed", "estimated"):
        priced = [
            (a, a.outcome.cost_usd)
            for a in trace.attempts
            if a.outcome
            and a.outcome.cost_basis == basis
            and a.outcome.cost_usd is not None
        ]
        if priced:
            total = sum(c for _, c in priced)
            wasted = sum(c for a, c in priced if failure(trace, a))
            # Dividing a partial total by every success would understate the price.
            complete = len(priced) == len(trace.attempts) and good
            yield [
                basis,
                f"{len(priced)}/{len(trace.attempts)}",
                f"{total:.6f}",
                f"{wasted:.6f}",
                f"{total / good:.6f}" if complete else "—",
            ]


def render(trace: Trace) -> str:
    run = trace.run
    versions = run.versions.model_dump()
    out = [
        "# Voice benchmark report",
        "",
        f"**{BANNER[run.evidence]}**",
        "",
        "Versions: " + ", ".join(f"{k} `{v}`" for k, v in versions.items()),
        "",
        "Clocks: "
        + ", ".join(
            f"`{name}` ({c.layer}, ±{c.uncertainty_ms:g} ms)"
            for name, c in run.clocks.items()
        ),
        "",
        "## Latency at the speaker",
        "",
        *table(
            "Interval|Start|Target ms|Attempts|Measured|Failed|Unmeasured|Median ms|p95 ms|Within target",
            target_rows(trace),
        ),
        unexercised(trace),
        "",
        "Median and p95 cover measured attempts only. Within target divides by every attempt, so failed and unmeasured attempts count against it. With fewer than 20 measured attempts, p95 is the slowest one.",
        "",
        "## Reliability",
        "",
        *table("Measure|Result|Goal", reliability_rows(trace)),
    ]
    if failures := list(failure_rows(trace)):
        counts = ", ".join(f"{r} {n}" for r, n in sorted(reasons(trace).items()))
        out += [
            "## Failed turns",
            "",
            f"By reason: {counts}",
            "",
            *table("Turn|Start|Reason|Audible response|Observed", failures),
        ]
    out += [
        "## Server timing",
        "",
        "Diagnostic only. API completion and delivered bytes do not prove playback. Times cover successful turns.",
        "",
        *table(
            "Interval|Start|Attempts|Failed|Observed|Median ms|p95 ms",
            server_rows(trace),
        ),
    ]
    if costs := list(cost_rows(trace)):
        out += [
            "## Cost",
            "",
            *table(
                "Basis|Turns priced|Total USD|Spent on failures|USD per successful turn",
                costs,
            ),
        ]
    return "\n".join(out).rstrip() + "\n"


async def exchange(host: str, port: int, *events: Any) -> list[Any]:
    """One Wyoming connection. Returns events up to the stage's final one."""
    received = []
    async with AsyncTcpClient(host, port, read_timeout=20) as client:
        for event in events:
            await client.write_event(event.event())
        while (event := await client.read_event()) is not None:
            received.append((time.monotonic() * 1000, event))
            if not (AudioStart.is_type(event.type) or AudioChunk.is_type(event.type)):
                break
    return received


async def loopback(
    sessions: int, turns: int, delay_ms: float, fail_every: int, bridge: str
) -> list[dict[str, Any]]:
    """Drive the real bridge with a fake provider. Cold means a new Bridge."""
    from realtime import Bridge

    host = "127.0.0.1"
    total = sessions * turns
    records: list[dict[str, Any]] = [
        {
            "type": "run",
            "schema": 1,
            "evidence": "loopback",
            "attempts": total,
            "versions": {
                "satellite": "none",
                "firmware": "none",
                "bridge": bridge,
                "provider": "fake",
                "model": f"delay-{delay_ms:g}ms-"
                + (f"fault-every-{fail_every}" if fail_every else "no-faults"),
            },
            "clocks": {"host": {"layer": "server", "uncertainty_ms": 1}},
        }
    ]
    # Refuse a bad label before the run instead of after it.
    try:
        ADAPTER.validate_json(json.dumps(records[0]))
    except ValidationError:
        raise ValueError("the bridge label must look like a version") from None

    def mark(turn: str, event: str, at: float) -> None:
        records.append(
            {
                "type": "event",
                "turn": turn,
                "event": event,
                "clock": "host",
                "t_ms": round(at, 3),
            }
        )

    async def one(turn: str, port: int, broken: bool) -> str | None:
        """Run the three stages. Returns a failure reason or None."""
        # Unique audio per turn exposes a stale or substituted reply.
        audio = secrets.token_bytes(24000)

        async def speak(*_: Any) -> bytes:
            await asyncio.sleep(delay_ms / 1000)
            if broken:
                raise ValueError("fault injected")
            mark(turn, "provider_done", time.monotonic() * 1000)
            return audio

        with patch("realtime.speak", speak):
            # The input is sent at once, so this includes connecting and sending it.
            mark(turn, "input_end", time.monotonic() * 1000)
            heard = await exchange(
                host,
                port,
                Transcribe(language="en"),
                AudioStart(16000, 2, 1),
                AudioChunk(16000, 2, 1, bytes(16000)),
                AudioStop(),
            )
            reference = Transcript.from_event(heard[-1][1]).text
            handled = await exchange(
                host, port, Transcript(reference, context={"device_id": "demo"})
            )
        reason = "provider_error" if broken else "other"
        if Error.is_type(handled[-1][1].type):
            return reason
        reply = Handled.from_event(handled[-1][1]).text or ""
        played = await exchange(host, port, Synthesize(text=reply))
        chunks = [(t, e) for t, e in played if AudioChunk.is_type(e.type)]
        # A local failure cue also arrives as audio. Only the answer counts.
        if b"".join(AudioChunk.from_event(e).audio for _, e in chunks) != audio:
            return reason
        mark(turn, "first_chunk", chunks[0][0])
        return None

    for number in range(total):
        turn = f"t{number + 1:02d}"
        fresh = number % turns == 0
        if fresh:
            server = await asyncio.start_server(
                Bridge({"ha": host, "device": "demo"}, "unused").handle,  # type: ignore[no-untyped-call]
                host,
                0,
            )
            port = server.sockets[0].getsockname()[1]
        records.append(
            {
                "type": "turn",
                "turn": turn,
                "start": "cold" if fresh else "warm",
                "expects": ["answer"],
            }
        )
        broken = bool(fail_every) and (number + 1) % fail_every == 0
        try:
            async with asyncio.timeout(25):
                reason = await one(turn, port, broken)
        except TimeoutError:
            reason = "timeout"
        except (
            OSError,
            EOFError,
            ValueError,
            KeyError,
            IndexError,
            TypeError,
            AttributeError,
        ):
            reason = "other"
        outcome: dict[str, Any] = {"type": "outcome", "turn": turn, "status": "ok"}
        if reason:
            outcome |= {"status": "failed", "reason": reason}
        records.append(outcome)
        if (number + 1) % turns == 0:
            server.close()
            await server.wait_closed()
    return records


def onsets(path: Path, threshold_db: float, gap_ms: int) -> list[tuple[int, int]]:
    """Start and end in ms of each sound above a threshold, on 10 ms windows."""
    if not -120 <= threshold_db < 0:
        raise ValueError("use a threshold from -120 up to 0 dB")
    with wave.open(str(path)) as recording:
        if (recording.getnchannels(), recording.getsampwidth()) != (1, 2):
            raise ValueError("use a 16-bit mono recording")
        rate = recording.getframerate()
        window = max(1, rate // 100)
        floor = 32768 * 10 ** (threshold_db / 20)
        found: list[tuple[int, int]] = []
        frames = 0
        while raw := recording.readframes(window):
            samples = array.array("h", raw)
            # Count frames, because 10 ms is not a whole number of them at every rate.
            at = round(frames * 1000 / rate)
            frames += len(samples)
            end = round(frames * 1000 / rate)
            if math.sqrt(sum(s * s for s in samples) / len(samples)) >= floor:
                if found and at - found[-1][1] < gap_ms:
                    found[-1] = (found[-1][0], end)
                else:
                    found.append((at, end))
        if not frames:
            raise ValueError("the recording has no audio")
    return found


def number(low: float, high: float, kind: type = int) -> Callable[[str], float]:
    def check(value: str) -> float:
        parsed: float = kind(value)
        if not low <= parsed <= high:
            raise argparse.ArgumentTypeError(f"use {low:g} to {high:g}")
        return parsed

    return check


def schema() -> str:
    return json.dumps(ADAPTER.json_schema(by_alias=True), indent=2) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    replay = commands.add_parser("replay", help="report on a trace")
    replay.add_argument("trace", type=Path)
    loop = commands.add_parser("loopback", help="trace the bridge with a fake provider")
    loop.add_argument("trace", type=Path, help="file to write, outside Git")
    loop.add_argument("--sessions", type=number(1, 500), default=20)
    loop.add_argument(
        "--turns",
        type=number(1, 30),
        default=6,
        help="per session, within the bridge's hourly limit",
    )
    loop.add_argument("--delay-ms", type=number(0, 15000, float), default=50)
    loop.add_argument(
        "--fail-every", type=number(0, 10**6), default=7, help="0 for none"
    )
    loop.add_argument("--bridge", default="unrecorded", help="commit under test")
    sound = commands.add_parser("onsets", help="time the sounds in a local WAV")
    sound.add_argument("recording", type=Path)
    sound.add_argument("--threshold-db", type=float, default=-45)
    sound.add_argument(
        "--gap-ms",
        type=number(0, 10000),
        default=50,
        help="join sounds separated by less than this",
    )
    commands.add_parser("schema", help="print the contract as JSON Schema")
    args = parser.parse_args()
    try:
        if args.command == "schema":
            print(schema(), end="")
        elif args.command == "onsets":
            sounds = onsets(args.recording, args.threshold_db, args.gap_ms)
            if not sounds:
                print("nothing is above the threshold", file=sys.stderr)
            for start, end in sounds:
                print(json.dumps({"start_ms": start, "end_ms": end}))
        else:
            if args.command == "loopback":
                # The bridge prints its own status, which would corrupt the report.
                with contextlib.redirect_stdout(sys.stderr):
                    records = asyncio.run(
                        loopback(
                            args.sessions,
                            args.turns,
                            args.delay_ms,
                            args.fail_every,
                            args.bridge,
                        )
                    )
                args.trace.write_text("".join(json.dumps(r) + "\n" for r in records))
            print(render(load(args.trace)), end="")
    except (TraceError, OSError, ValueError, wave.Error, EOFError) as error:
        sys.exit(f"benchmark: {error}")


if __name__ == "__main__":
    main()
