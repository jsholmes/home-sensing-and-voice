"""One bounded Frigate poll. The caller owns authentication and transport."""

from collections.abc import Callable
from time import time

from apps.sensing.zones import camera_snapshot

ReadJSON = Callable[[str, dict[str, str | int]], object]
LIMIT = 100


def poll_camera(
    camera: str,
    read_json: ReadJSON,
    *,
    coverage_ok: bool = False,
    clock: Callable[[], float] = time,
) -> dict[str, object]:
    """Return a single display record. An absent record is always unknown.

    Use a trusted per-camera allowlist. The reader must enforce deadlines and
    byte limits, bypass caches and raise OSError or ValueError on failure.
    Only attest coverage after checking event persistence, person tracking,
    clock agreement and history for this camera. Never re-stamp a cached poll.
    """
    if coverage_ok is not True or not camera or camera == "all" or "," in camera:
        return {}
    try:
        stats = read_json("/api/stats", {})
        service = stats.get("service") if isinstance(stats, dict) else None
        updated = service.get("last_updated") if isinstance(service, dict) else None
        if type(updated) is not int or updated <= 0:
            return {}
        # Frigate's after filter uses start time. A long visit can end now.
        events = read_json(
            "/api/events",
            {
                "cameras": camera,
                "labels": "person",
                "include_thumbnails": 0,
                "limit": LIMIT,
            },
        )
    except (OSError, ValueError):
        return {}
    acquired = clock()
    if not (0 < updated <= acquired < updated + 90):
        return {}
    snapshot = camera_snapshot(
        camera,
        stats,
        events,
        acquired_at=acquired,
        coverage_ok=isinstance(events, list) and len(events) < LIMIT,
    )
    return {**snapshot, "acquired_at": acquired, "stats_at": updated}
