"""Seven invented scenes, replayed through the receiver and the doorway scorer.

Positions are made up in room coordinates. They are not ODS output and say nothing
about what a real board would detect.
"""

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from random import Random

from apps.sensing.doorway import (
    QUIET,
    Crossing,
    Episode,
    State,
    Stream,
    pulses,
    score,
)

from .stream import STALE_AFTER_MS, Point, Receiver, View

END_MS = 16_000
TICK_MS = 250  # Frame period and display step
DELAY_MS = 50  # Ordinary acquisition-to-arrival delay

WALK = ((-0.6, 0.6, 5000), (0.6, 5.4, 11_000))  # x, y, time at each end
STILL = (1.6, 1.8)
WALL_Y, DOOR_X, DOOR_Z = 3.0, 0.45, 2.1
ZONE_X, ZONE_Y = 0.6, (2.6, 3.4)  # Half width, near and far edges

Delivery = tuple[int, dict[str, object]]  # Arrival time, unvalidated frame
Span = tuple[int, int, State]  # From, up to but not including, zone state (ms)


@dataclass(frozen=True, slots=True)
class Scene:
    key: str
    name: str
    note: str
    deliveries: tuple[Delivery, ...]
    walker: bool = True
    camera: Stream = field(default=pulses((8, 10)))
    crossings: tuple[Crossing, ...] = (Crossing(8, 8, "exit"),)


def cloud(at: int, *, walker: bool = True, still: bool = True) -> list[dict[str, float]]:
    """A few jittered points per target. The same time always gives the same points."""
    rng = Random(9800 + at)

    def body(x: float, y: float, n: int, low: float, high: float) -> Iterator[dict]:
        for i in range(n):
            yield {
                "x": round(x + rng.uniform(-0.12, 0.12), 2),
                "y": round(y + rng.uniform(-0.1, 0.1), 2),
                "z": round(low + (high - low) * i / (n - 1), 2),
            }

    points = list(body(*STILL, 5, 0.45, 1.15)) if still else []
    (x0, y0, t0), (x1, y1, t1) = WALK
    if walker and t0 <= at <= t1:
        done = (at - t0) / (t1 - t0)
        points += body(x0 + (x1 - x0) * done, y0 + (y1 - y0) * done, 9, 0.2, 1.7)
    return points


def deliver(
    *,
    keep: Callable[[int], bool] = lambda at: True,
    delay: Callable[[int], int] = lambda at: DELAY_MS,
    points: Callable[[int], list] = cloud,
    restart_ms: int = END_MS + 1,
) -> tuple[Delivery, ...]:
    out: list[Delivery] = []
    for at in range(0, END_MS + 1, TICK_MS):
        if keep(at):
            fresh = at >= restart_ms
            out.append((at + delay(at), {
                "session": "run-2" if fresh else "run-1",
                "seq": (at - (restart_ms if fresh else 0)) // TICK_MS,
                "acquired_ms": at,
                "points": points(at),
            }))  # fmt: skip
    return tuple(sorted(out, key=lambda d: d[0]))


def _sparse(at: int) -> list[dict[str, float]]:
    return cloud(at, walker=False, still=at < 4000)


def _damaged(at: int) -> list:
    bad = (
        {"x": float("nan"), "y": 2.0, "z": 1.0},
        {"x": 0.0, "y": 9.9, "z": 1.0},
        {"x": 0.0, "y": 2.0},
        {"x": "0.0", "y": 2.0, "z": 1.0},
    )
    extra = [bad[at // TICK_MS % len(bad)]] if 6500 <= at <= 8500 else []
    return cloud(at) + extra


SCENES = (
    Scene("walk", "Doorway walk",
          "A walker passes through the doorway while a second target stays still. "
          "Every frame arrives.",
          deliver()),
    Scene("empty", "Empty, then silent",
          "Points stop at 4 s but frames keep coming until 8.75 s. After that the stream "
          "is silent. Neither stretch has points to draw, and neither proves an empty room.",
          deliver(keep=lambda at: at < 9000, points=_sparse),
          walker=False, camera=QUIET, crossings=()),
    Scene("dropped", "Dropped frames",
          "Two missing frames near 3 s are short enough to ride out. A longer gap from "
          "6.5 s hides the doorway crossing.",
          deliver(keep=lambda at: at not in (3000, 3250) and not 6500 <= at <= 9000)),
    Scene("delayed", "Delayed frames",
          "Frames taken from 6 s to 9 s arrive 1.5 s late. They are already stale on "
          "arrival. Any that arrive after a newer frame are discarded.",
          deliver(delay=lambda at: DELAY_MS + 1500 * (6000 <= at <= 9000))),
    Scene("restarted", "Sensor restart",
          "Frames stop after 6 s. A new session starts at sequence 0 with the walker "
          "already in the doorway. That first sighting is not a new arrival.",
          deliver(keep=lambda at: not 6000 < at < 8000, restart_ms=8000)),
    Scene("invalid", "Invalid points",
          "From 6.5 s to 8.5 s each frame has one bad point: not a number, out of "
          "bounds, missing a coordinate or text. The whole frame is rejected.",
          deliver(points=_damaged)),
    Scene("missing", "No stream",
          "No frame ever arrives. Nothing is known about the room.",
          ()),
)  # fmt: skip


def in_zone(p: Point) -> bool:
    return abs(p.x) <= ZONE_X and ZONE_Y[0] <= p.y <= ZONE_Y[1] and p.z <= DOOR_Z


def zone_state(view: View) -> State:
    if view.current is None:
        return "unavailable"
    return "on" if any(map(in_zone, view.current)) else "off"


def replay(scene: Scene) -> tuple[list[dict], list[dict]]:
    """Accepted frames, then what a viewer could know at the instant of each tick."""
    rx, queue = Receiver(), list(scene.deliveries)
    frames: list[dict] = []
    ticks: list[dict] = []
    for now in range(0, END_MS + 1, TICK_MS):
        while queue and queue[0][0] <= now:
            arrived, payload = queue.pop(0)
            if rx.receive(payload, arrived) == "accepted" and rx.frame is not None:
                frames.append(rx.frame.model_dump())
        view = rx.view(now)
        ticks.append({
            "status": view.status,
            "frame": len(frames) - 1 if view.frame else None,
            "age_ms": view.age_ms,
            "zone": zone_state(view),
            "skipped": rx.skipped,
            "late": rx.late,
            "rejected": rx.rejected,
            "restarts": rx.restarts,
        })  # fmt: skip
    return frames, ticks


def evidence(scene: Scene) -> tuple[Span, ...]:
    """Exact zone states between arrivals and expiries, independent of display ticks.

    A restart breaks continuity even without silence, so its arrival is also unknown.
    """
    rx, start = Receiver(), 0
    spans: list[Span] = []
    arrivals = [d for d in scene.deliveries if d[0] <= END_MS]
    for until, payload in [*arrivals, (END_MS + 1, None)]:
        expiry = rx.frame.stale_from_ms if rx.frame else start
        fresh_until = min(max(start, expiry), until)
        spans.append((start, fresh_until, zone_state(rx.view(start))))
        spans.append((fresh_until, until, "unavailable"))
        if until <= END_MS:
            restarts = rx.restarts
            rx.receive(payload, until)
            if rx.restarts != restarts:
                spans.append((until, until + 1, "unavailable"))
        start = until
    return tuple(span for span in spans if span[0] < span[1])


def zone_stream(spans: Sequence[Span]) -> Stream:
    """Whole-second states for the doorway scorer. Second s covers the milliseconds
    after s - 1 up to and including s. Any unknown one makes that second unavailable."""
    changes: list[tuple[int, State]] = []
    for second in range(END_MS // 1000 + 1):
        first, last = max(0, (second - 1) * 1000 + 1), second * 1000
        states = {state for start, end, state in spans if start <= last and end > first}
        state: State = "on" if "on" in states else "off"
        if not states or "unavailable" in states:
            state = "unavailable"
        if not changes or changes[-1][1] != state:
            changes.append((second, state))
    return tuple(changes)


def rehearse(scene: Scene) -> str:
    """Can this radar stream corroborate the invented camera crossing?"""
    result = score(
        Episode(scene.name, scene.camera, zone_stream(evidence(scene)), QUIET,
                scene.crossings, END_MS // 1000),
        "camera + radar",
    )  # fmt: skip
    return result.outcomes[0] if result.outcomes else "none"


def payload(chosen: Sequence[Scene] = SCENES) -> dict:
    scenes = []
    for scene in chosen:
        frames, ticks = replay(scene)
        scenes.append({
            "key": scene.key,
            "name": scene.name,
            "note": scene.note,
            "walker": scene.walker,
            "rehearsal": rehearse(scene),
            "frames": frames,
            "ticks": ticks,
        })  # fmt: skip
    return {
        "tick_ms": TICK_MS,
        "stale_after_ms": STALE_AFTER_MS,
        "room": {
            "walk": [list(end[:2]) for end in WALK],
            "still": STILL,
            "wall_y": WALL_Y,
            "door_x": DOOR_X,
            "door_z": DOOR_Z,
            "zone_x": ZONE_X,
            "zone_y": ZONE_Y,
        },
        "scenes": scenes,
    }
