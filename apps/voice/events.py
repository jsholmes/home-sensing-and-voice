"""Synthetic event decisions only. No connectors, credentials, timers or live inputs."""

from dataclasses import dataclass
from enum import IntEnum, StrEnum


class Topic(StrEnum):
    DEMO_LINK = "demo_link"
    DEMO_JOB = "demo_job"


class Level(IntEnum):
    INFO = 1
    NORMAL = 2
    URGENT = 3


class Decision(StrEnum):
    DISABLED = "disabled"
    QUIET = "quiet_hours"
    DIGEST = "would_summarize"
    REVIEW = "would_review"
    PRIORITY = "would_prioritize"
    DUPLICATE = "duplicate"
    ACK = "ack_recorded"
    ACKNOWLEDGED = "already_acknowledged"
    UNKNOWN = "unknown_incident"
    CONFLICT = "conflicting_id"
    FUTURE = "future"
    EXPIRED = "expired"


def check(value: int, upper: int) -> None:
    if type(value) is not int or not 0 <= value < upper:
        raise ValueError("outside synthetic range")


@dataclass(frozen=True, slots=True)
class Event:
    number: int
    topic: Topic
    level: Level
    created: int

    def __post_init__(self) -> None:
        check(self.number, 256)
        check(self.created, 86400)
        if type(self.topic) is not Topic or type(self.level) is not Level:
            raise ValueError("unknown demo code")


@dataclass(frozen=True, slots=True)
class Record:
    second: int
    number: int
    decision: Decision


class Preview:
    """One simulated day. Incident numbers cannot be reused during a replay."""

    def __init__(self, *, dry_run: bool = False) -> None:
        if type(dry_run) is not bool:
            raise TypeError("explicit boolean required")
        self._preview = dry_run
        self._seen: dict[int, Event] = {}
        self._ack: set[int] = set()
        self._history: list[Record] = []

    @property
    def history(self) -> tuple[Record, ...]:
        return tuple(self._history)

    def _log(self, now: int, number: int, decision: Decision) -> Decision:
        self._history.append(Record(now, number, decision))
        return decision

    def _time(self, now: int) -> None:
        check(now, 86400)
        if self._history and now < self._history[-1].second:
            raise ValueError("monotonic time went backwards")

    def evaluate(self, event: Event, now: int, local_minute: int) -> Decision:
        if not self._preview:
            return Decision.DISABLED
        if type(event) is not Event:
            raise ValueError("demo events only")
        self._time(now)
        check(local_minute, 1440)
        previous = self._seen.get(event.number)
        if previous and (event.topic, event.created) != (
            previous.topic,
            previous.created,
        ):
            result = Decision.CONFLICT
        elif event.created > now:
            result = Decision.FUTURE
        elif now - event.created >= 900:
            result = Decision.EXPIRED
        elif event.number in self._ack:
            result = Decision.ACKNOWLEDGED
        elif previous and previous.level >= event.level:
            result = Decision.DUPLICATE
        else:
            self._seen[event.number] = event
            if event.level == Level.URGENT:
                result = Decision.PRIORITY
            elif not 7 * 60 <= local_minute < 22 * 60:
                result = Decision.QUIET
            elif event.level == Level.INFO:
                result = Decision.DIGEST
            else:
                result = Decision.REVIEW
        return self._log(now, event.number, result)

    def acknowledge(self, number: int, now: int) -> Decision:
        if not self._preview:
            return Decision.DISABLED
        self._time(now)
        check(number, 256)
        event = self._seen.get(number)
        if event is None:
            result = Decision.UNKNOWN
        elif now - event.created >= 900:
            result = Decision.EXPIRED
        elif number in self._ack:
            result = Decision.ACKNOWLEDGED
        else:
            self._ack.add(number)
            result = Decision.ACK
        return self._log(now, number, result)


def demo() -> str:
    normal = Event(1, Topic.DEMO_LINK, Level.NORMAL, 0)
    urgent = Event(1, Topic.DEMO_LINK, Level.URGENT, 0)
    default = Preview().evaluate(urgent, 0, 0)
    simulation = Preview(dry_run=True)
    simulation.evaluate(normal, 0, 0)
    simulation.evaluate(normal, 1, 0)
    simulation.evaluate(urgent, 2, 0)
    simulation.acknowledge(1, 3)
    simulation.evaluate(urgent, 4, 0)
    simulation.evaluate(urgent, 900, 15)
    simulation.evaluate(Event(2, Topic.DEMO_JOB, Level.INFO, 25200), 25200, 420)
    simulation.evaluate(Event(3, Topic.DEMO_LINK, Level.NORMAL, 25201), 25201, 420)
    return "\n".join(
        [
            f"Default {default}",
            "Synthetic dry run | elapsed s | incident | decision",
            *(
                f"preview | {r.second} | {r.number} | {r.decision}"
                for r in simulation.history
            ),
        ]
    )


if __name__ == "__main__":
    print(demo())
