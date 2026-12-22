"""Offline speaker hint policy. No enrollment audio or authentication capability."""

import asyncio
import json
import math
import statistics
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class Candidate:
    label: str
    score: float


@dataclass(frozen=True)
class Hint:
    candidate: str | None = None
    confidence: float | None = None


class Consent:
    """Ephemeral opt-in roster for fixture labels, with no biometric storage."""

    def __init__(self):
        self.allowed: set[tuple[str, str]] = set()

    def enroll(self, site: str, label: str, *, approved: bool = False) -> None:
        if approved is not True or not site or not label:
            raise PermissionError("explicit consent required")
        self.allowed.add((site, label))

    def revoke(self, site: str, label: str) -> None:
        self.allowed.discard((site, label))


def decide(site: str, roster: Consent, candidates: tuple[Candidate, ...]) -> Hint:
    if not isinstance(candidates, tuple) or not candidates or len(candidates) > 32:
        return Hint()
    labels = set()
    for item in candidates:
        if (
            not isinstance(item, Candidate)
            or not isinstance(item.label, str)
            or type(item.score) not in (float, int)
            or not 0 <= item.score <= 1
            or item.label in labels
            or (site, item.label) not in roster.allowed
        ):
            return Hint()
        labels.add(item.label)
    ranked = sorted(candidates, key=lambda x: x.score, reverse=True)
    first = ranked[0]
    if first.score < 0.9 or (len(ranked) > 1 and first.score - ranked[1].score < 0.15):
        return Hint()
    return Hint(first.label, first.score)


async def parallel[T](
    site: str,
    roster: Consent,
    identify: Callable[[], Awaitable[tuple[Candidate, ...]]],
    dialogue: Callable[[], Awaitable[T]],
    *,
    budget_ms: int = 80,
) -> tuple[T, Hint]:
    """Speculate alongside the ordinary answer. Drop late hints and check consent again."""
    if budget_ms <= 0 or not any(s == site for s, _ in roster.allowed):
        return await dialogue(), Hint()

    deadline = asyncio.get_running_loop().time() + budget_ms / 1000

    async def lookup() -> tuple[Candidate, ...]:
        async with asyncio.timeout_at(deadline):
            output = await identify()
            return output if asyncio.get_running_loop().time() <= deadline else ()

    pending = asyncio.create_task(lookup())
    try:
        answer = await dialogue()
        if not pending.done() or pending.cancelled() or pending.exception() is not None:
            return answer, Hint()
        return answer, decide(site, roster, pending.result())
    finally:
        if not pending.done():
            pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)


# Artificial candidate scores. Include deliberate misses to check the report.
SCENARIOS = (
    ("a", 0.98, 0.10),
    ("b", 0.1, 0.96),
    ("a", 0.79, 0.76),
    ("b", 0.99, 0.1),
    (None, 0.2, 0.3),
    (None, 0.97, 0.95),
    (None, 0.93, 0.1),
    (None, 0.15, 0.4),
)


def assess(cases: tuple[tuple[str | None, float, float], ...]) -> dict:
    roster = Consent()
    for label in ("a", "b"):
        roster.enroll("fixture", label, approved=True)
    known = unknown = false_accepts = false_rejects = wrong_known = 0
    times = []
    for truth, first, second in cases:
        candidates = (Candidate("a", first), Candidate("b", second))
        start = time.perf_counter_ns()
        result = decide("fixture", roster, candidates)
        times.append((time.perf_counter_ns() - start) / 1_000_000)
        if truth is None:
            unknown += 1
            false_accepts += result.candidate is not None
        else:
            known += 1
            if result.candidate is None:
                false_rejects += 1
            elif truth != result.candidate:
                wrong_known += 1
    return {
        "known": known,
        "unknown": unknown,
        "false_accepts": false_accepts,
        "false_rejects": false_rejects,
        "wrong_known": wrong_known,
        "median_ms": statistics.median(times) if times else None,
        "p95_ms": sorted(times)[math.ceil(len(times) * 0.95) - 1] if times else None,
    }


if __name__ == "__main__":
    print("Invented scores · measured decision overhead only")
    print(json.dumps(assess(SCENARIOS), indent=2))
