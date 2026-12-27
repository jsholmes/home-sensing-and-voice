"""Exercise the real template with a frozen clock and synthetic HA state."""

import ast
import unittest
from pathlib import Path
from typing import Any

from jinja2 import StrictUndefined
from jinja2.sandbox import SandboxedEnvironment

from apps.sensing.zone_bridge import LIMIT, poll_camera

TEMPLATE = SandboxedEnvironment(undefined=StrictUndefined).from_string(
    Path(__file__).with_name("zones.jinja").read_text()
)
FEED = "sensor.demo_camera_bridge"
MOTION = "binary_sensor.demo_motion"
EVENT = {
    "camera": "approach",
    "label": "person",
    "false_positive": False,
    "start_time": 100,
    "end_time": 995,
    "data": {"description": "hidden"},
}


class ZoneBridgeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.stats: dict[str, Any] = {
            "service": {"last_updated": 1000},
            "cameras": {
                "approach": {
                    "camera_fps": 5,
                    "process_fps": 4,
                    "detection_enabled": True,
                }
            },
        }
        self.events: list[object] = [EVENT]
        self.states = {FEED: "ok", MOTION: "on"}
        self.sample: object = 999

    def read(self, path: str, params: dict[str, str | int]) -> object:
        if path == "/api/stats":
            self.assertEqual(params, {})
            return self.stats
        self.assertEqual(path, "/api/events")
        self.assertEqual(
            params,
            {
                "cameras": "approach",
                "labels": "person",
                "limit": LIMIT,
                "include_thumbnails": 0,
            },
        )
        return self.events

    def poll(self) -> dict[str, object]:
        return poll_camera("approach", self.read, coverage_ok=True, clock=lambda: 1000)

    def render(self, row: object, now: float = 1000) -> list[dict[str, Any]]:
        attrs = {
            (FEED, "cameras"): {"approach": row},
            (MOTION, "sampled_at"): self.sample,
        }
        result = TEMPLATE.render(
            states=lambda entity: self.states.get(entity, "unknown"),
            state_attr=lambda entity, key: attrs.get((entity, key)),
            now=lambda: now,
            as_timestamp=lambda value: value,
        )
        rows: list[dict[str, Any]] = ast.literal_eval(result)
        return rows

    def test_long_visit_just_ended_and_repeated_cached_payload(self) -> None:
        row = self.poll()
        self.assertEqual(
            row,
            {"state": "person_seen", "at": 995, "acquired_at": 1000, "stats_at": 1000},
        )
        self.assertEqual(
            self.render(row, 1089)[2],
            {
                "zone": "approach",
                "source": "camera",
                "state": "person_seen",
                "at": 995,
                "expires_at": 1090,
            },
        )
        for now in [999, 1090, 1180]:
            self.assertEqual(self.render(row, now)[2]["state"], "unknown")
        self.states[FEED] = "unavailable"
        self.assertEqual(self.render(row)[2]["state"], "unknown")

    def test_older_stats_bound_lease(self) -> None:
        self.stats["service"]["last_updated"] = 920
        row = self.poll()
        self.assertEqual(self.render(row)[2]["expires_at"], 1010)
        self.assertEqual(self.render(row, 1010)[2]["state"], "unknown")
        for stamp in (910, 1001, True, None, 10**400):
            self.stats["service"]["last_updated"] = stamp
            self.assertEqual(self.poll(), {})

    def test_expiry_and_open_tracks(self) -> None:
        self.events = [EVENT | {"end_time": 881}]
        row = self.poll()
        self.assertEqual(self.render(row)[2]["expires_at"], 1001)
        self.assertEqual(self.render(row, 1001)[2]["state"], "unknown")
        self.events = [EVENT | {"end_time": None}]
        self.assertEqual(self.render(self.poll())[2]["state"], "track_open_unconfirmed")
        self.events = []
        self.assertEqual(self.render(self.poll())[2]["state"], "no_recent_event")

    def test_partial_coverage_and_failures(self) -> None:
        def fail(*args: object) -> object:
            raise TimeoutError("hidden")

        self.assertEqual(poll_camera("approach", fail, coverage_ok=True), {})
        self.assertEqual(poll_camera("approach", self.read, clock=lambda: 1000), {})
        good = self.poll()
        self.events = [EVENT] * LIMIT
        self.assertEqual(self.render(self.poll())[2]["state"], "unknown")
        for record in [
            None,
            {},
            "invalid",
            *[
                good | change
                for change in (
                    {"state": "bogus"},
                    {"state": "no_recent_event", "at": 995},
                    {"state": "person_seen", "at": 1001},
                    {"state": "person_seen", "at": True},
                    {"state": "person_seen", "at": "995"},
                    {"stats_at": False},
                    {"acquired_at": float("nan")},
                    {"stats_at": 1001},
                )
            ],
        ]:
            self.assertEqual(self.render(record)[2]["state"], "unknown")

    def test_heartbeat_is_not_an_activation(self) -> None:
        active, missing, _ = self.render({})
        self.assertEqual(
            active,
            {
                "zone": "zone_a",
                "source": "sensor",
                "state": "active",
                "at": 999,
                "expires_at": 1089,
            },
        )
        self.assertEqual(missing["state"], "unknown")
        self.states[MOTION] = "off"
        self.assertEqual(self.render({}, 1088)[0]["state"], "quiet")
        self.assertEqual(self.render({}, 1089)[0]["state"], "unknown")
        for sample in [None, 1001, False, "999", float("inf"), 10**400]:
            self.sample = sample
            self.assertEqual(self.render({})[0]["state"], "unknown")
        self.sample = 999
        self.states[MOTION] = "unavailable"
        self.assertEqual(self.render({})[0]["state"], "unknown")
