"""Voice trace contract, version 1. One JSON record per line, no free text.

Records hold ordinals, fixed vocabulary, versions and times. Unknown fields are
rejected so that transcripts, rooms and addresses have nowhere to go.
"""

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

Target = Literal[
    "wake_cue", "answer", "action", "live_answer", "interruption", "follow_up"
]
Start = Literal["cold", "warm"]
AcousticEvent = Literal[
    "wake_end",
    "cue_start",
    "request_end",
    "filler_start",
    "answer_start",
    "action_confirmed",
    "failure_cue_start",
    "interrupt_start",
    "output_halted",
]
ServerEvent = Literal[
    "input_end",
    "provider_first_audio",
    "provider_done",
    "first_chunk",
    "cancel_sent",
    "provider_stopped",
]
Reason = Literal[
    "wake_missed",
    "busy",
    "timeout",
    "empty",
    "provider_error",
    "incomplete",
    "expired",
    "wrong_answer",
    "not_halted",
    "other",
]

SERVER_EVENTS = get_args(ServerEvent)
REPLIES = ("answer_start", "action_confirmed")
ANSWERS = ("answer", "action", "live_answer", "follow_up")

TurnId = Annotated[str, Field(pattern=r"^t[0-9]{2,6}$")]
ClockId = Annotated[str, Field(pattern=r"^(mic|bridge|host)[0-9]{0,3}$")]
Version = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")]
Milliseconds = Annotated[float, Field(ge=0)]


class Record(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, allow_inf_nan=False
    )


class Clock(Record):
    """One monotonic source. Use a new name after a reboot or for a new recording."""

    layer: Literal["acoustic", "server"]
    uncertainty_ms: Milliseconds


class Versions(Record):
    satellite: Version
    firmware: Version
    bridge: Version
    provider: Version
    model: Version


class Run(Record):
    type: Literal["run"]
    schema_version: Literal[1] = Field(alias="schema")
    evidence: Literal["synthetic", "loopback", "physical"]
    attempts: Annotated[int, Field(ge=1)]
    versions: Versions
    clocks: Annotated[
        dict[ClockId, Clock],
        Field(min_length=1, json_schema_extra={"additionalProperties": False}),
    ]
    listen_hours: Annotated[float, Field(gt=0)] | None = None


class Turn(Record):
    """Written before the attempt, so an abandoned turn still counts."""

    type: Literal["turn"]
    turn: TurnId
    start: Start
    expects: Annotated[list[Target], Field(min_length=1)]


class Event(Record):
    type: Literal["event"]
    turn: TurnId
    event: AcousticEvent | ServerEvent
    clock: ClockId
    t_ms: Milliseconds


class Outcome(Record):
    type: Literal["outcome"]
    turn: TurnId
    status: Literal["ok", "failed"]
    reason: Reason | None = None
    cost_usd: Annotated[float, Field(ge=0)] | None = None
    cost_basis: Literal["estimated", "observed"] | None = None


class FalseWake(Record):
    type: Literal["false_wake"]
    clock: ClockId
    t_ms: Milliseconds


AnyRecord = Annotated[
    Run | Turn | Event | Outcome | FalseWake, Field(discriminator="type")
]
ADAPTER: TypeAdapter[Run | Turn | Event | Outcome | FalseWake] = TypeAdapter(AnyRecord)


class TraceError(ValueError):
    pass


@dataclass
class Attempt:
    turn: Turn
    events: list[Event] = field(default_factory=list)
    outcome: Outcome | None = None

    def first(self, name: str) -> Event | None:
        return next((e for e in self.events if e.event == name), None)

    def count(self, *names: str) -> int:
        return sum(e.event in names for e in self.events)


@dataclass
class Trace:
    run: Run
    attempts: list[Attempt]
    false_wakes: int

    @property
    def acoustic(self) -> bool:
        return any(c.layer == "acoustic" for c in self.run.clocks.values())


def parse(text: str) -> Trace:
    """Validate a whole trace. Errors name the line and never echo its contents."""
    run: Run | None = None
    attempts: dict[str, Attempt] = {}
    false_wakes = 0
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue

        def fail(message: str, number: int = number) -> TraceError:
            return TraceError(f"line {number}: {message}")

        try:
            record = ADAPTER.validate_json(line)
        except ValidationError as error:
            kinds = sorted({e["type"] for e in error.errors(include_input=False)})
            raise fail("invalid record (" + ", ".join(kinds) + ")") from None
        if isinstance(record, Run):
            if run:
                raise fail("second run record")
            run = record
            if (run.evidence == "loopback") == any(
                c.layer == "acoustic" for c in run.clocks.values()
            ):
                raise fail("only loopback runs, and all of them, lack acoustic clocks")
            continue
        if not run:
            raise fail("the run record must come first")
        if isinstance(record, Turn):
            if record.turn in attempts:
                raise fail("repeated turn")
            if len(set(record.expects)) != len(record.expects):
                raise fail("repeated target")
            if sum(t in ANSWERS for t in record.expects) > 1:
                raise fail("a turn has one kind of answer")
            attempts[record.turn] = Attempt(record)
            continue
        if isinstance(record, (Event, FalseWake)):
            clock = run.clocks.get(record.clock)
            if not clock:
                raise fail("undeclared clock")
            name = record.event if isinstance(record, Event) else "false_wake"
            wanted = "server" if name in SERVER_EVENTS else "acoustic"
            if clock.layer != wanted:
                raise fail(f"{name} needs {wanted} evidence")
        if isinstance(record, FalseWake):
            if run.listen_hours is None:
                raise fail("false_wake needs listen_hours on the run")
            false_wakes += 1
            continue
        attempt = attempts.get(record.turn)
        if not attempt:
            raise fail("turn was not opened")
        if isinstance(record, Outcome):
            if attempt.outcome:
                raise fail("second outcome")
            if (record.status == "failed") != (record.reason is not None):
                raise fail("failed outcomes, and only those, need a reason")
            if (record.cost_usd is None) != (record.cost_basis is None):
                raise fail("cost_usd and cost_basis go together")
            if record.reason == "wake_missed" and (
                "wake_cue" not in attempt.turn.expects
            ):
                raise fail("wake_missed needs a turn that expects wake_cue")
            attempt.outcome = record
            continue
        # Only replies may repeat: a second one is the duplicate being counted.
        if record.event not in REPLIES and attempt.first(record.event):
            raise fail("repeated event")
        if any(
            e.clock == record.clock and e.t_ms > record.t_ms for e in attempt.events
        ):
            raise fail("time went backwards on one clock")
        if record.event == "provider_stopped" and not attempt.first("cancel_sent"):
            raise fail("provider_stopped requires cancel_sent")
        attempt.events.append(record)
    if not run:
        raise TraceError("no run record")
    if len(attempts) != run.attempts:
        raise TraceError(
            f"run planned {run.attempts} attempts but the trace has {len(attempts)}"
        )
    return Trace(run, list(attempts.values()), false_wakes)


def load(path: Path) -> Trace:
    return parse(path.read_text(encoding="utf-8"))


def reasons(trace: Trace) -> Counter[str]:
    return Counter(r for a in trace.attempts if (r := failure(trace, a)))


# Interval endpoints and VISION.md target in milliseconds.
TARGETS: dict[Target, tuple[str, str, str, int]] = {
    "wake_cue": ("Wake phrase to audible cue", "wake_end", "cue_start", 150),
    "answer": ("Speech to first audible answer", "request_end", "answer_start", 500),
    "action": (
        "Speech to confirmed action",
        "request_end",
        "action_confirmed",
        300,
    ),
    "live_answer": (
        "Live-data question to useful answer",
        "request_end",
        "answer_start",
        800,
    ),
    "interruption": (
        "Interruption to halted output",
        "interrupt_start",
        "output_halted",
        150,
    ),
    "follow_up": ("Follow-up to first answer", "request_end", "answer_start", 400),
}


def interval(attempt: Attempt, start: str, end: str) -> float | None:
    """Difference on one clock. Two clocks never produce a number."""
    a, b = attempt.first(start), attempt.first(end)
    return b.t_ms - a.t_ms if a and b and a.clock == b.clock else None


def failure(trace: Trace, attempt: Attempt) -> str | None:
    """Reason a turn failed, or None.

    An "ok" outcome cannot hide a missing reply, a failure cue or speech that
    kept playing.
    """
    if not attempt.outcome:
        return "no_outcome"
    if attempt.outcome.reason:
        return attempt.outcome.reason
    if trace.acoustic:
        if attempt.first("failure_cue_start"):
            return "failure_cue"
        for target in attempt.turn.expects:
            _, start, end, _ = TARGETS[target]
            if not attempt.first(end):
                return "not_halted" if target == "interruption" else "no_playback"
            if (interval(attempt, start, end) or 0) < 0:
                return "premature"
    return None
