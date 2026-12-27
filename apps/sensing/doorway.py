"""Offline doorway trial. Invented episodes test the scoring rules, not real sensors.

Every arm sees the same camera stream and reviewed crossings. The camera proposes a
crossing when a person appears. Radar or CSI can only corroborate that proposal, so
neither can recover a crossing the camera missed. Proposals never see the review.

A stalled source must arrive here as "unavailable". Silence cannot be told apart from
"no change". No activation means no evidence, never an empty room. Direction is the
reviewer's label and is not inferred.
"""

import argparse
import itertools
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, get_args

State = Literal["on", "off", "unavailable"]
Stream = tuple[tuple[int, State], ...]  # State changes, whole seconds from the start
Outcome = Literal["found", "missed", "ambiguous", "lost"]
Arm = Literal["camera only", "camera + radar", "camera + CSI"]
ARMS: tuple[Arm, ...] = get_args(Arm)


@dataclass(frozen=True, slots=True)
class Rules:
    pair_s: int = 5  # Camera and sensor activations at most this far apart
    review_s: int = 3  # Slack on either side of the reviewed bounds

    def __post_init__(self) -> None:
        if any(type(v) is not int or v < 0 for v in (self.pair_s, self.review_s)):
            raise ValueError("windows must be whole, non-negative seconds")


@dataclass(frozen=True, slots=True)
class Crossing:
    earliest: int
    latest: int
    direction: Literal["entry", "exit"]


@dataclass(frozen=True, slots=True)
class Episode:
    """One reviewed recording. The review is assumed complete from 0 to end."""

    name: str
    camera: Stream
    radar: Stream
    csi: Stream
    crossings: tuple[Crossing, ...] = ()
    end: int = 60

    def __post_init__(self) -> None:
        if type(self.end) is not int or self.end <= 0:
            raise ValueError("episode duration must be positive whole seconds")
        for stream in (self.camera, self.radar, self.csi):
            times = [at for at, _ in stream]
            if any(type(t) is not int or not 0 <= t <= self.end for t in times):
                raise ValueError("reading outside episode")
            if any(a >= b for a, b in itertools.pairwise(times)):
                raise ValueError("readings must be in strict time order")
            if any(state not in get_args(State) for _, state in stream):
                raise ValueError("unrecognized state")
        for c in self.crossings:
            if (
                type(c.earliest) is not int
                or type(c.latest) is not int
                or not 0 <= c.earliest <= c.latest <= self.end
                or c.direction not in ("entry", "exit")
            ):
                raise ValueError("invalid reviewed bounds")


@dataclass(frozen=True, slots=True)
class Score:
    outcomes: tuple[Outcome, ...]  # One per reviewed crossing, in order
    activations: int  # Camera proposals = found + the four fates below
    false: int  # Claimed, but no reviewed crossing accounts for it
    ambiguous: int  # Several pairings fit
    lost: int  # Sensor coverage was incomplete, so not corroborated or refuted
    uncorroborated: int  # Sensor was covered and did not newly activate
    blind_s: int  # Any required source unavailable


def activations(stream: Stream) -> list[int]:
    """Observed off-to-on changes. A first, repeated or reconnected "on" is not one."""
    pairs = itertools.pairwise(stream)
    return [at for (_, was), (at, now) in pairs if (was, now) == ("off", "on")]


def gaps(stream: Stream, end: int) -> list[tuple[int, int]]:
    """Half-open intervals with no usable state, including before the first reading."""
    edges: Stream = ((0, "unavailable"), *stream)
    stops = [at for at, _ in stream] + [end]
    return [(a, b) for (a, s), b in zip(edges, stops) if s == "unavailable" and a < b]


def covered(stream: Stream, end: int, lo: int, hi: int) -> bool:
    """Whether any off-to-on change in lo..hi would have been seen.

    A change at lo needs a usable state before lo, so recovery at lo is too late.
    """
    previous = next((s for at, s in reversed(stream) if at < lo), "unavailable")
    return (
        hi <= end
        and previous != "unavailable"
        and all(s != "unavailable" for at, s in stream if lo <= at <= hi)
    )


def group(
    points: Sequence[int], windows: Sequence[tuple[int, int]]
) -> list[tuple[set[int], list[int]]]:
    """Join points to every inclusive window they fit. Shared points merge windows."""
    groups: list[tuple[set[int], list[int]]] = []
    for p in points:
        hits = {i for i, (lo, hi) in enumerate(windows) if lo <= p <= hi}
        members = [p]
        for g in [g for g in groups if g[0] & hits]:
            groups.remove(g)
            hits, members = hits | g[0], g[1] + members
        groups.append((hits, members))
    return groups


def score(ep: Episode, arm: Arm, rules: Rules = Rules()) -> Score:
    sensor = {"camera only": None, "camera + radar": ep.radar, "camera + CSI": ep.csi}[
        arm
    ]
    seen = activations(ep.camera)

    # Decide what this arm would claim, without looking at the review.
    claims = seen
    contested: list[int] = []
    lost: list[int] = []
    if sensor is not None:
        near = [(t - rules.pair_s, t + rules.pair_s) for t in seen]
        support = {
            i: len(ids) for ids, _ in group(activations(sensor), near) for i in ids
        }
        claims = [t for i, t in enumerate(seen) if support.get(i) == 1]
        contested = [t for i, t in enumerate(seen) if support.get(i, 0) > 1]
        lost = [
            t
            for i, t in enumerate(seen)
            if i not in support and not covered(sensor, ep.end, *near[i])
        ]

    # Compare with the review. One claim can account for at most one crossing.
    windows = [
        (c.earliest - rules.review_s, c.latest + rules.review_s) for c in ep.crossings
    ]
    decided: dict[int, Outcome] = {}
    false = ambiguous = 0
    for ids, times in group(claims, windows):
        # Several points may fit only one broad window even if other
        # windows overlap it. Match earliest deadlines first to count
        # unavoidable extra claims without assigning anyone an identity.
        remaining = set(ids)
        for t in sorted(times):
            fits = [i for i in remaining if windows[i][0] <= t <= windows[i][1]]
            if fits:
                remaining.remove(min(fits, key=lambda i: windows[i][1]))
            else:
                false += 1
        if len(ids) > 1:
            ambiguous += len(ids) - len(remaining)
        decided |= {i: "found" if len(ids) == 1 else "ambiguous" for i in ids}

    def unclaimed(lo: int, hi: int) -> Outcome:
        if any(lo <= t <= hi for t in contested):
            return "ambiguous"
        if any(lo <= t <= hi for t in lost) or not covered(ep.camera, ep.end, lo, hi):
            return "lost"
        return "missed"

    blind = gaps(ep.camera, ep.end) + (
        gaps(sensor, ep.end) if sensor is not None else []
    )
    return Score(
        outcomes=tuple(decided.get(i) or unclaimed(*w) for i, w in enumerate(windows)),
        activations=len(seen),
        false=false,
        ambiguous=ambiguous + len(contested),
        lost=len(lost),
        uncorroborated=len(seen) - len(claims) - len(contested) - len(lost),
        blind_s=sum(any(a <= t < b for a, b in blind) for t in range(ep.end)),
    )


QUIET: Stream = ((0, "off"),)


def pulses(*spans: tuple[int, int]) -> Stream:
    changes: list[tuple[int, State]] = [(0, "off")]
    for on, off in spans:
        changes += [(on, "on"), (off, "off")]
    return tuple(changes)


# Columns are camera, radar, CSI, review. Times are invented.
EPISODES = (
    Episode("entry", pulses((20, 26)), pulses((23, 28)), pulses((22, 30)),
            (Crossing(21, 22, "entry"),)),
    Episode("exit, sensor first", pulses((21, 27)), pulses((18, 22)), pulses((17, 25)),
            (Crossing(20, 21, "exit"),)),
    Episode("passerby", pulses((20, 30)), QUIET, QUIET),
    Episode("passerby, unrelated motion", pulses((20, 30)), pulses((22, 25)),
            pulses((23, 29))),
    Episode("two together, one track", pulses((20, 28)), pulses((21, 27)), pulses((21, 30)),
            (Crossing(20, 21, "entry"), Crossing(21, 22, "exit"))),
    Episode("two close, CSI merges", pulses((20, 23), (26, 30)), pulses((19, 21), (28, 31)),
            pulses((23, 33)), (Crossing(20, 21, "entry"), Crossing(26, 27, "entry"))),
    Episode("radar held on", pulses((20, 26)), ((0, "off"), (2, "on")), pulses((21, 29)),
            (Crossing(20, 21, "exit"),)),
    Episode("CSI reconnects on", pulses((20, 26)), pulses((22, 27)),
            ((0, "off"), (10, "unavailable"), (21, "on"), (30, "off")),
            (Crossing(20, 21, "entry"),)),
    Episode("camera outage", ((0, "off"), (15, "unavailable"), (40, "off")),
            pulses((21, 26)), pulses((20, 28)), (Crossing(20, 21, "exit"),)),
    Episode("passerby, radar outage", pulses((20, 26)),
            ((0, "off"), (15, "unavailable"), (40, "off")), QUIET),
    Episode("window edge, CSI 1 s late", pulses((20, 26)), pulses((25, 29)),
            pulses((26, 32)), (Crossing(16, 17, "entry"),)),
    Episode("camera blind spot", QUIET, pulses((21, 26)), pulses((20, 28)),
            (Crossing(20, 21, "exit"),)),
)  # fmt: skip


def brief(s: Score) -> str:
    """Crossing outcomes, then unmatched proposals. A dash means nothing to report."""
    parts = [f"{n} {o}" for o, n in Counter(s.outcomes).items()]
    if s.false:
        parts.append(f"{s.false} false")
    unresolved = s.lost + s.ambiguous
    if unresolved:
        noun = "proposal" if unresolved == 1 else "proposals"
        parts.append(f"{unresolved} unresolved {noun}")
    return ", ".join(parts) or "-"


def report(episodes: Sequence[Episode] = EPISODES, rules: Rules = Rules()) -> str:
    scores = {arm: [score(ep, arm, rules) for ep in episodes] for arm in ARMS}
    crossings = [c for ep in episodes for c in ep.crossings]
    width = max(
        18,
        2 + max((len(brief(s)) for rows in scores.values() for s in rows), default=0),
    )
    lines = [
        "Synthetic doorway trial. Invented data, not evidence of sensor accuracy.",
        (
            f"{len(episodes)} episodes, {len(crossings)} reviewed crossings, "
            f"{sum(ep.end for ep in episodes)} s. Pair within {rules.pair_s} s, "
            f"review slack {rules.review_s} s."
        ),
        "",
        f"{'Episode':28}" + "".join(f"{arm:{width}}" for arm in ARMS),
    ]
    for i, ep in enumerate(episodes):
        lines.append(
            f"{ep.name:28}" + "".join(f"{brief(scores[a][i]):{width}}" for a in ARMS)
        )

    lines += ["", (f"{'Reviewed crossings':20}{'n':>4}{'found':>7}{'missed':>8}"
              f"{'ambiguous':>11}{'lost':>6}{'entry':>8}{'exit':>7}")]  # fmt: skip
    for arm in ARMS:
        outcomes = [o for s in scores[arm] for o in s.outcomes]
        n = Counter(outcomes)
        ways = Counter(c.direction for c in crossings)
        hit = Counter(c.direction for c, o in zip(crossings, outcomes) if o == "found")
        lines.append(
            f"{arm:20}{len(outcomes):4}{n['found']:7}{n['missed']:8}{n['ambiguous']:11}"
            f"{n['lost']:6}" + f"{hit['entry']}/{ways['entry']}".rjust(8)
            + f"{hit['exit']}/{ways['exit']}".rjust(7)
        )  # fmt: skip

    lines += ["", (f"{'Camera activations':20}{'n':>4}{'found':>7}{'false':>8}"
              f"{'ambiguous':>11}{'lost':>6}{'uncorroborated':>16}{'blind s':>9}")]  # fmt: skip
    for arm in ARMS:
        rows = scores[arm]
        lines.append(
            f"{arm:20}{sum(s.activations for s in rows):4}"
            f"{sum(s.outcomes.count('found') for s in rows):7}{sum(s.false for s in rows):8}"
            f"{sum(s.ambiguous for s in rows):11}{sum(s.lost for s in rows):6}"
            f"{sum(s.uncorroborated for s in rows):16}{sum(s.blind_s for s in rows):9}"
        )
    return "\n".join([
        *(line.rstrip() for line in lines),
        "",
        "Ambiguous and lost are unknown, neither a success nor a miss. Entry and exit",
        "are reviewer labels, shown as found/reviewed. No activation does not mean empty.",
    ])  # fmt: skip


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Score invented doorway episodes offline"
    )
    parser.add_argument("--pair-s", type=int, default=Rules().pair_s)
    parser.add_argument("--review-s", type=int, default=Rules().review_s)
    args = parser.parse_args(argv)
    try:
        rules = Rules(args.pair_s, args.review_s)
    except ValueError as error:
        parser.error(str(error))
    print(report(rules=rules))


if __name__ == "__main__":
    main()
