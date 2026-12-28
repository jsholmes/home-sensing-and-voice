"""Withheld choreography with independently specified reference intervals.

References include hidden positive time. A gap therefore costs coverage even
when abstaining is the appropriate behavior. No reference enters inference.
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from statistics import mean

from .engine import STEP, Axis, Report, infer
from .scenes import Scene, observe


@dataclass(frozen=True)
class Reference:
    # Half-open tick spans. Sleep and feeding can overlap.
    naps: tuple[tuple[int, int], ...]
    feeds: tuple[tuple[int, int, str], ...]


HOLDOUT = (
    Scene(4, "crib", obj="bottle", rhythm=True),
    Scene(3, "held", obj="breast", touch=True, rocking=True),
    Scene(6, "held", "open", "bottle", True, True, rocking=True, a="mouth"),
    Scene(5, "held", "closed", "bottle", True, True, rocking=True, b="eyes"),
    Scene(3, "held", "closed", rocking=True),
    Scene(2, "transfer", "closed", a="all"),
    Scene(4, "crib", "closed", b="eyes"),
    Scene(2, "crib", "closed", a="offline", b="offline"),
    Scene(4, "crib", "closed"),
    Scene(3, "crib", obj="pacifier", touch=True, rhythm=True),
    Scene(4, "unknown", "open", "other", True, True),
    Scene(4, "held", moving=True),
    Scene(2, "held", "open", "breast", True, True, a="mouth", b="mouth"),
    Scene(5, "held", "open", "breast", True, True, b="offline"),
    Scene(3, "held", "closed", moving=True),
    Scene(2, "held", "closed"),
    Scene(3, "held", eyes="open"),
    # Awake with closed eyes. Then non-feeding contact, visually indistinguishable
    # from an earlier positive. The reference deliberately breaks both rules.
    Scene(6, "held", "closed", rocking=True),
    Scene(6, "unknown", "open", "other", True, True),
)
# Tick 51-54 is deliberately ambiguous motion while behaviorally awake.
REFERENCE = Reference(
    ((13, 33), (54, 56)), ((7, 18, "bottle"), (36, 40, "uncertain"), (44, 51, "breast"))
)


def _pairs(
    reference: Sequence[tuple[int, int]], proposed: Sequence[tuple[int, int]]
) -> list[tuple[int, int]]:
    """Maximum ordered one-to-one matches at temporal IoU >= 0.3, then best IoU."""
    scores = [[(0, 0.0)] * (len(proposed) + 1) for _ in range(len(reference) + 1)]
    matches = []
    for i, (a, b) in enumerate(reference, 1):
        for j, (c, d) in enumerate(proposed, 1):
            best = max(scores[i - 1][j], scores[i][j - 1])
            iou = (min(b, d) - max(a, c)) / (max(b, d) - min(a, c))
            if iou >= 0.3:
                count, total = scores[i - 1][j - 1]
                best = max(best, (count + 1, total + iou))
            scores[i][j] = best
    i, j = len(reference), len(proposed)
    while i and j:
        if scores[i][j] == scores[i - 1][j]:
            i -= 1
        elif scores[i][j] == scores[i][j - 1]:
            j -= 1
        else:
            matches.append((i - 1, j - 1))
            i -= 1
            j -= 1
    return matches[::-1]


Metrics = dict[str, dict[str, int | float | None]]


def score(report: Report, ref: Reference) -> Metrics:
    n = len(report["rows"])
    result: Metrics = {}
    axes: tuple[tuple[Axis, str, Sequence[tuple[int, int]]], ...] = (
        ("sleep", "asleep", ref.naps),
        ("feed", "active", [(a, b) for a, b, _ in ref.feeds]),
    )
    for axis, positive, spans in axes:
        truth = {i for a, b in spans for i in range(a, b)}
        values = [r[axis] for r in report["rows"]]
        events = [x for x in report["intervals"] if x["axis"] == axis]
        predicted = [(e["start"] // STEP, e["end"] // STEP) for e in events]
        matches = _pairs(spans, predicted)

        errors = [
            [STEP * abs(spans[i][k] - predicted[j][k]) for i, j in matches]
            for k in (0, 1)
        ]

        def avg(data: list[int]) -> float | None:
            return round(mean(data), 1) if data else None

        result[axis] = {
            "ticks": n,
            "positive_ticks": len(truth),
            "abstained": values.count("unknown"),
            "false_positive_ticks": sum(
                v == positive and i not in truth for i, v in enumerate(values)
            ),
            "missed_positive_ticks": sum(values[i] != positive for i in truth),
            "wrong_or_unknown": sum(
                v == "unknown" or (v == positive) != (i in truth)
                for i, v in enumerate(values)
            ),
            "matched": len(matches),
            "missed_events": len(spans) - len(matches),
            "extra_events": len(events) - len(matches),
            "mean_start_error_s": avg(errors[0]),
            "mean_end_error_s": avg(errors[1]),
            "mean_confirmation_delay_s": avg(
                [events[j]["confirmed"] - STEP * spans[i][0] for i, j in matches]
            ),
            "duration_bias_s": (values.count(positive) - len(truth)) * STEP,
        }
    feeding = {i for a, b, _ in ref.feeds for i in range(a, b)}
    methods = Counter(
        f"{label} -> {report['rows'][i]['method']}"
        for a, b, label in ref.feeds
        for i in range(a, b)
    )
    methods.update(
        f"none -> {row['method']}"
        for i, row in enumerate(report["rows"])
        if i not in feeding and row["feed"] == "active"
    )
    result["method_ticks"] = dict(sorted(methods.items()))
    return result


def evaluate() -> dict[str, Metrics]:
    events = observe(HOLDOUT, seed=982451653)
    end = STEP * (sum(s.ticks for s in HOLDOUT) - 1)
    results = {
        arm: score(infer([e for e in events if e.view in arm], as_of=end), REFERENCE)
        for arm in ("A", "B", "AB")
    }
    results["abstain"] = score(infer([], as_of=end), REFERENCE)
    return results
