import unittest
from typing import cast

from apps.sensing.zones import camera_snapshot

FEED = {"camera_fps": 5.5, "process_fps": 4, "detection_enabled": True}
STATS = {"cameras": {"gate": FEED, "lane": None}}
EVENT = {
    "camera": "gate",
    "label": "person",
    "false_positive": False,
    "start_time": 50,
    "end_time": 290.5,
    "data": {"description": "synthetic"},
}
UNKNOWN = {"state": "unknown", "at": 0}
NO_RECENT = {"state": "no_recent_event", "at": 0}
OPEN = {"state": "track_open_unconfirmed", "at": 0}
BAD_NUMBERS: tuple[object, ...] = (
    None,
    True,
    False,
    "5",
    [],
    {},
    0,
    -1,
    float("nan"),
    float("inf"),
    -float("inf"),
    10**400,
    1e300,
)


def snapshot(
    events: object,
    *,
    camera: str = "gate",
    stats: object = STATS,
    acquired_at: float = 300,
    coverage_ok: bool = True,
) -> dict[str, str | float]:
    return camera_snapshot(
        camera, stats, events, acquired_at=acquired_at, coverage_ok=coverage_ok
    )


class ZoneTest(unittest.TestCase):
    def test_newest_closed_end_only(self) -> None:
        older = EVENT | {"start_time": 250, "end_time": 260}
        for events in ([EVENT, older], [older, EVENT]):
            self.assertEqual(snapshot(events), {"state": "person_seen", "at": 290.5})
        instant = EVENT | {"start_time": 300, "end_time": 300}
        self.assertEqual(snapshot([instant]), {"state": "person_seen", "at": 300})

    def test_empty_and_expired_history(self) -> None:
        self.assertEqual(snapshot([], acquired_at=10), NO_RECENT)
        self.assertEqual(
            snapshot([EVENT], acquired_at=410.499),
            {"state": "person_seen", "at": 290.5},
        )
        for now in (410.5, 500):
            self.assertEqual(snapshot([EVENT], acquired_at=now), NO_RECENT)

    def test_open_track_precedes_closed_without_poll_refresh(self) -> None:
        for start in (50, 299):
            track = EVENT | {"start_time": start, "end_time": None}
            for events in ([track], [track, EVENT], [EVENT, track]):
                for now in (300, 600):
                    self.assertEqual(snapshot(events, acquired_at=now), OPEN)

    def test_ignore_valid_false_positives(self) -> None:
        rejected = EVENT | {"false_positive": True, "end_time": 299}
        events = [rejected, rejected | {"end_time": None}]
        self.assertEqual(snapshot(events), NO_RECENT)
        self.assertEqual(
            snapshot(events + [EVENT]), {"state": "person_seen", "at": 290.5}
        )
        self.assertEqual(snapshot([rejected | {"end_time": 301}]), UNKNOWN)

    def test_explicit_coverage_and_valid_clock_required(self) -> None:
        for events in ([], [EVENT], [EVENT | {"end_time": None}]):
            flag: object
            for flag in (False, None, 1, "true", []):
                with self.subTest(coverage=flag):
                    self.assertEqual(
                        snapshot(events, coverage_ok=cast(bool, flag)), UNKNOWN
                    )
            for value in BAD_NUMBERS:
                with self.subTest(clock=value):
                    self.assertEqual(
                        snapshot(events, acquired_at=cast(float, value)), UNKNOWN
                    )

    def test_camera_and_full_stats_required(self) -> None:
        camera: object
        stats: object
        for camera in ("lane", "missing", "", " ", None, []):
            with self.subTest(camera=camera):
                self.assertEqual(snapshot([], camera=cast(str, camera)), UNKNOWN)
        for stats in (None, [], {}, FEED, {"cameras": []}, {"cameras": {"gate": []}}):
            with self.subTest(stats=stats):
                self.assertEqual(snapshot([], stats=stats), UNKNOWN)

    def test_reported_connection_quality_overrides_positive_fps(self) -> None:
        for quality in ("unusable", "poor", "new", None, True, "fair", "excellent"):
            stats = {"cameras": {"gate": FEED | {"connection_quality": quality}}}
            expected = NO_RECENT if quality in ("excellent", "fair") else UNKNOWN
            self.assertEqual(snapshot([], stats=stats), expected)

    def test_detection_and_both_fps_required(self) -> None:
        for key in FEED:
            bad = (
                (None, False, 1, "true", [])
                if key == "detection_enabled"
                else BAD_NUMBERS
            )
            missing = {k: v for k, v in FEED.items() if k != key}
            for feed in [missing] + [FEED | {key: value} for value in bad]:
                with self.subTest(feed=feed):
                    stats = {"cameras": {"gate": feed, "lane": FEED}}
                    for events in ([], [EVENT]):
                        self.assertEqual(snapshot(events, stats=stats), UNKNOWN)

    def test_list_and_explicit_event_fields_required(self) -> None:
        for events in (None, {}, "[]", (), EVENT):
            with self.subTest(events=events):
                self.assertEqual(snapshot(events), UNKNOWN)
        for key in ("camera", "label", "start_time", "end_time", "false_positive"):
            with self.subTest(missing=key):
                self.assertEqual(
                    snapshot([{k: v for k, v in EVENT.items() if k != key}]), UNKNOWN
                )

    def test_malformed_row_invalidates_whole_response(self) -> None:
        changes: list[dict[str, object]] = [
            {"camera": "lane"},
            {"label": "car"},
            {"end_time": 49},
            {"end_time": 301},
            {"start_time": 301, "end_time": None},
        ]
        flags: tuple[object, ...] = (None, 0, 1, "false", [])
        changes.extend({"false_positive": flag} for flag in flags)
        changes.extend({"start_time": value} for value in BAD_NUMBERS)
        changes.extend(
            {"end_time": value} for value in BAD_NUMBERS if value is not None
        )
        track = EVENT | {"end_time": None}
        row: object
        for row in [None, [], "person", {}] + [EVENT | change for change in changes]:
            with self.subTest(row=row):
                events: object
                for events in ([row], [EVENT, row], [track, row], [row, track]):
                    self.assertEqual(snapshot(events), UNKNOWN)
