"""Anonymous, recent person evidence from Frigate. Only metadata leaves this adapter."""

import math
from collections.abc import Iterable, Mapping
from typing import TypeGuard


def _number(value: object) -> TypeGuard[float]:
    return type(value) in (int, float) and math.isfinite(value)


def camera_evidence(
    events: Iterable[Mapping[str, object]], fps: Mapping[str, float], now: float
) -> dict[str, float]:
    """Return newest observed person timestamp per processing camera, in epoch seconds.

    A long open track without a new observation must expire. Never use poll
    time as detection time. Missing evidence says nothing about vacancy.
    """
    seen: dict[str, float] = {}
    for event in events:
        camera = event.get("camera")
        if not isinstance(camera, str) or camera not in fps:
            continue
        rate = fps[camera]
        if not _number(rate) or rate <= 0:
            continue
        if event.get("label") != "person" or event.get("false_positive"):
            continue
        start = event.get("start_time")
        end = event.get("end_time")
        stamp = start if end is None else end
        if not _number(start) or not _number(stamp):
            continue
        if 0 < start <= stamp <= now and now - stamp < 120:
            seen[camera] = max(stamp, seen.get(camera, 0.0))
    return seen
