"""Reduce decoded Frigate responses to anonymous, time-limited person evidence."""

from typing import TypeGuard


def _positive_number(value: object) -> TypeGuard[float]:
    # Bound before converting even very large JSON integers to float. The
    # comparison also excludes infinities and NaN, and the type excludes bool.
    return (type(value) is int or type(value) is float) and 0 < value <= 2**53 - 1


def camera_snapshot(
    camera: str, stats: object, events: object, *, acquired_at: float, coverage_ok: bool
) -> dict[str, str | float]:
    """Validate one allowlisted camera's stats and complete person event list.

    The caller checks coverage, including truncation, and queries without a
    start-time cutoff. Only a closed event supplies an observation timestamp.
    """
    unknown: dict[str, str | float] = {"state": "unknown", "at": 0}
    if (
        coverage_ok is not True
        or not _positive_number(acquired_at)
        or not isinstance(camera, str)
        or not camera.strip()
        or not isinstance(stats, dict)
        or not isinstance(events, list)
    ):
        return unknown

    cameras = stats.get("cameras")
    feed = cameras.get(camera) if isinstance(cameras, dict) else None
    if (
        not isinstance(feed, dict)
        or feed.get("detection_enabled") is not True
        or (
            "connection_quality" in feed
            and feed["connection_quality"] not in ("excellent", "fair")
        )
        or not _positive_number(feed.get("camera_fps"))
        or not _positive_number(feed.get("process_fps"))
    ):
        return unknown

    latest_end = 0.0
    open_track = False
    for event in events:
        if (
            not isinstance(event, dict)
            or event.get("camera") != camera
            or event.get("label") != "person"
            or type(event.get("false_positive")) is not bool
            or "end_time" not in event
        ):
            return unknown
        start, end = event.get("start_time"), event["end_time"]
        if not _positive_number(start) or start > acquired_at:
            return unknown
        if end is not None and (
            not _positive_number(end) or not start <= end <= acquired_at
        ):
            return unknown
        if event["false_positive"]:
            continue
        if end is None:
            open_track = True
        else:
            latest_end = max(latest_end, end)

    if open_track:
        return {"state": "track_open_unconfirmed", "at": 0}
    if latest_end and acquired_at - latest_end < 120:
        return {"state": "person_seen", "at": latest_end}
    return {"state": "no_recent_event", "at": 0}
