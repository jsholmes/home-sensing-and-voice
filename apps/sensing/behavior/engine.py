"""Retrospective replay of two aligned views of one synthetic target.

One burst per view per tick. No association across unseen subjects or blind gaps.
Only in-process, closed-vocabulary observations enter this module.
"""

from collections import defaultdict, deque
from collections.abc import Iterable
from typing import Literal, TypedDict

from pydantic import BaseModel, ConfigDict, Field

STEP = 10
LIMIT = 86400
UNKNOWN = "unknown"
Axis = Literal["sleep", "feed"]
Source = tuple[str, int]


class Stamp(BaseModel):
    model_config = ConfigDict(
        strict=True, frozen=True, extra="forbid", hide_input_in_errors=True
    )
    t: int = Field(ge=0, lt=LIMIT, multiple_of=STEP)
    received: int = Field(ge=0)
    uncertainty_ms: int = Field(ge=0, default=0)
    view: Literal["A", "B"]
    session: int = Field(ge=0)
    seq: int = Field(ge=0)


Replay = tuple[tuple[int, int], ...]


class Evidence(Stamp):
    replay_bits: Replay | None = Field(
        default=None, exclude=True, repr=False, min_length=9, max_length=9
    )
    burst_key: int | None = Field(default=None, exclude=True, repr=False)
    motion: float | None = Field(default=None, ge=0, le=1)
    relative_travel_px: float | None = Field(default=None, ge=0, le=15)
    min_contrast: float | None = Field(default=None, ge=0, le=1)
    status: Literal["ok", "frozen", "offline", "poor"] = "ok"
    present: bool | None = None
    eye_open: bool | None = None
    relative_motion: bool | None = None
    held: bool | None = None
    in_crib: bool | None = None
    crossing: bool | None = None
    contact: bool | None = None
    rhythm: bool | None = None
    bottle_shape: bool | None = None
    breast_shape: bool | None = None
    pacifier: bool | None = None


class View(TypedDict):
    view: str
    cues: list[str]


class Row(TypedDict):
    t: int
    sleep: str
    feed: str
    method: str
    support: str
    visibility: str
    health: str
    reasons: list[str]
    views: list[View]


class Interval(TypedDict):
    axis: Axis
    start: int
    end: int
    confirmed: int
    onset: list[int | None]
    offset: list[int | None]


class Report(TypedDict):
    step: int
    rows: list[Row]
    intervals: list[Interval]


def _reused(a: Replay, b: Replay) -> bool:
    # Overlapping loops can contain many identical frames even when the
    # other frames change the burst mean. Match altered copies by the
    # pattern of within-burst deviations, independent of playback order.
    if len({k for k, _ in a} & {k for k, _ in b}) >= 5:
        return True

    # Pair nearest patterns first, counting each frame at most once. The
    # shared leading length bit is excluded from the active area.
    pairs = []
    for i, (_, u) in enumerate(a):
        for j, (_, v) in enumerate(b):
            if u.bit_length() != v.bit_length():
                continue
            distance = (u ^ v).bit_count() / max(1, (u | v).bit_count() - 1)
            if distance <= 0.32:
                pairs.append((distance, i, j))
    left: set[int] = set()
    right: set[int] = set()
    for _, i, j in sorted(pairs):
        if i not in left and j not in right:
            left.add(i)
            right.add(j)
    return len(left) >= 8


def _index(
    events: Iterable[Evidence], now: int
) -> dict[int, dict[str, Evidence | None]]:
    # A conflicting duplicate invalidates both slots. No arrival-order tie breaks.
    ids: dict[tuple[str, int, int], dict[Evidence, Evidence]] = defaultdict(dict)
    for e in events:
        if not (e.t <= e.received <= now and e.received - e.t < STEP):
            continue
        group = ids[e.view, e.session, e.seq]
        content = e.model_copy(update={"received": 0})
        if content not in group or e.received < group[content].received:
            group[content] = e
    slots: dict[int, dict[str, Evidence | None]] = defaultdict(dict)
    for group in ids.values():
        for e in group.values():
            slot = slots[e.t]
            slot[e.view] = e if len(group) == 1 and e.view not in slot else None
    seen: set[tuple[str, int]] = set()
    recent: dict[str, deque[Replay]] = defaultdict(lambda: deque(maxlen=6))
    high: dict[str, tuple[int, int]] = {}
    for t in sorted(slots):
        for view, record in slots[t].items():
            if not record:
                continue
            e = record
            order = e.session, e.seq
            if order <= high.get(view, (-1, -1)) or e.uncertainty_ms > 500:
                slots[t][view] = None
            else:
                high[view] = order
                if e.burst_key is not None:
                    key = (view, e.burst_key)
                    if key in seen:
                        slots[t][view] = e.model_copy(update={"status": "frozen"})
                    seen.add(key)
                bits = e.replay_bits
                if bits is not None:
                    if any(_reused(bits, old) for old in recent[view]):
                        slots[t][view] = e.model_copy(update={"status": "frozen"})
                    recent[view].append(bits)
    return slots


def _describe(e: Evidence) -> list[str]:
    if e.status != "ok":
        return [e.status]
    if not e.present:
        return ["empty" if e.present is False else "obscured"]
    return [
        pos if cue else neg
        for cue, pos, neg in (
            (e.eye_open, "eyes open", "eyes closed"),
            (e.relative_motion, "relative motion", "low relative motion"),
            (e.contact, "contact", "no contact"),
            (e.rhythm, "rhythmic motion", "no rhythm"),
            (e.bottle_shape, "bottle shape", ""),
            (e.breast_shape, "breast proxy", ""),
            (e.pacifier, "pacifier", ""),
            (e.held, "held", ""),
            (e.in_crib, "crib", ""),
            (e.crossing, "transfer", ""),
        )
        if cue is not None and (cue or neg)
    ] or ["target only"]


def _votes(e: Evidence) -> tuple[str, str, str]:
    # Never assemble a positive from disconnected weak cues across views.
    sleep = feed = method = UNKNOWN
    if e.eye_open:
        sleep = "awake"
    elif e.eye_open is False and e.relative_motion is False:
        sleep = "asleep"
    if e.contact is False or e.pacifier:
        feed = "none"
    elif (
        e.contact
        and e.rhythm
        and e.pacifier is False
        and not (e.bottle_shape is False and e.breast_shape is False)
    ):
        feed = "active"
        if e.bottle_shape and not e.breast_shape:
            method = "bottle"
        elif e.breast_shape and not e.bottle_shape:
            method = "breast"
    return sleep, feed, method


def _fuse(
    t: int, slot: dict[str, Evidence | None]
) -> tuple[Row, dict[str, set[Source]]]:
    reasons: list[str] = []
    views: list[View] = []
    valid = []
    for view in ("A", "B"):
        e = slot.get(view)
        cues = _describe(e) if e else ["rejected" if view in slot else "missing"]
        views.append(View(view=view, cues=cues))
        if e and e.status == "ok":
            valid.append(e)
    present = [e for e in valid if e.present]
    health = ("offline", "degraded", "ok")[len(valid)]
    if not valid and any(e and e.status in ("frozen", "poor") for e in slot.values()):
        health = "degraded"
    if len(valid) < 2:
        reasons.append("Incomplete or rejected input")
    visibility = "hidden" if valid else UNKNOWN
    if any(e.present is False for e in valid):
        if present:
            reasons.append("Presence conflict")
            visibility = UNKNOWN
            present = []
        else:
            visibility = "empty"
    elif present:
        visibility = (
            "clear"
            if any(e.eye_open is not None for e in present)
            and any(e.contact is not None for e in present)
            else "partial"
        )
    if not present:
        reasons.append("No reliable target")

    def conflict(key: str) -> bool:
        return {getattr(e, key) for e in present} >= {True, False}

    contexts = {
        label
        for e in present
        for cue, label in (
            (e.held, "held"),
            (e.in_crib, "crib"),
            (e.crossing, "transfer"),
        )
        if cue
    }
    support = UNKNOWN
    if len(contexts) > 1 or any(map(conflict, ("held", "in_crib", "crossing"))):
        reasons.append("Support conflict")
    elif contexts:
        support = contexts.pop()

    voted = [(e, _votes(e)) for e in present]
    sources: dict[str, set[Source]] = {}
    states = []
    for i, (axis, keys) in enumerate(
        (
            ("sleep", ("eye_open", "relative_motion")),
            ("feed", ("contact", "rhythm", "pacifier")),
            ("method", ("bottle_shape", "breast_shape")),
        )
    ):
        choices = {v[i] for _, v in voted} - {UNKNOWN}
        if (
            len(choices) > 1
            or any(map(conflict, keys))
            or (
                axis == "method"
                and any(e.bottle_shape for e in present)
                and any(e.breast_shape for e in present)
            )
        ):
            reasons.append(f"Conflicting {axis} cues")
            choices.clear()
        state = next(iter(choices), UNKNOWN)
        states.append(state)
        sources[axis] = {
            (e.view, e.session) for e, v in voted if v[i] == state and state != UNKNOWN
        }
    sleep, feed, method = states
    if feed != "active":
        method = UNKNOWN
    elif method == UNKNOWN:
        method = "uncertain"
    if present and sleep == UNKNOWN:
        reasons.append("Sleep unresolved")
    if present and feed == UNKNOWN:
        reasons.append("Activity unresolved")
    return Row(
        t=t,
        sleep=sleep,
        feed=feed,
        method=method,
        support=support,
        visibility=visibility,
        health=health,
        views=views,
        reasons=reasons,
    ), sources


def infer(events: Iterable[Evidence], *, as_of: int) -> Report:
    """Recompute as known at as_of. Confirmation can revise earlier samples."""
    if type(as_of) is not int or not 0 <= as_of < LIMIT:
        raise ValueError("expected elapsed seconds within one day")
    slots = _index(events, as_of)
    fused = [_fuse(t, slots.get(t, {})) for t in range(0, as_of + 1, STEP)]
    rows = [r for r, _ in fused]
    intervals: list[Interval] = []

    def connected(i: int, axis: str) -> bool:
        return i > 0 and bool(fused[i - 1][1][axis] & fused[i][1][axis])

    # Clip resolution to whole seconds, expanding for accepted clock error.
    def bound(i: int, direction: int) -> int:
        t = i * STEP
        return max(
            0,
            t + direction * int(any(e and e.uncertainty_ms for e in slots[t].values())),
        )

    runs: list[tuple[Axis, int, int, int]] = []
    # No continuity without a common contributing view and uninterrupted session.
    rules: tuple[tuple[Literal["sleep", "feed", "method"], str | None, int], ...] = (
        ("sleep", "asleep", 3),
        ("feed", "active", 2),
        ("method", None, 2),
    )
    for axis, positive, count in rules:
        indices = range(len(rows))
        breaks = [
            i
            for i in indices
            if not connected(i, axis) or rows[i][axis] != rows[i - 1][axis]
        ]
        for start, end in zip(breaks, breaks[1:] + [len(rows)]):
            state = rows[start][axis]
            if state in (UNKNOWN, "uncertain"):
                continue
            needed = 2 if state == "awake" else count
            if end - start < needed:
                for row in rows[start:end]:
                    row[axis] = "uncertain" if axis == "method" else UNKNOWN
                    if axis == "feed":
                        row["method"] = UNKNOWN
                    row["reasons"].append(f"Provisional {axis} cue")
            elif state == positive and axis != "method":
                runs.append((axis, start, end, needed))

    # Resolve bounds only after provisional neighbors have been removed.
    for target, start, end, needed in runs:
        left = connected(start, target) and rows[start - 1][target] != UNKNOWN
        right = (
            end < len(rows) and connected(end, target) and rows[end][target] != UNKNOWN
        )
        at = (start + needed - 1) * STEP
        # Valid deliveries cannot cross a tick boundary. The first receipt
        # in the final tick that overlaps the previous one completes the run.
        received = min(
            e.received
            for e in slots[at].values()
            if e
            and (e.view, e.session)
            in (
                fused[start + needed - 1][1][target]
                & fused[start + needed - 2][1][target]
            )
        )
        intervals.append(
            Interval(
                axis=target,
                start=start * STEP,
                end=end * STEP,
                confirmed=received,
                onset=[bound(start - 1, -1) if left else None, bound(start, 1)],
                offset=[bound(end - 1, -1), bound(end, 1) if right else None],
            )
        )
    return Report(
        step=STEP, rows=rows, intervals=sorted(intervals, key=lambda x: x["start"])
    )
