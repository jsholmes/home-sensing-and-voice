"""Keep the optional warm path bounded, explicit and fresh on every turn."""

import json
import unittest
from unittest.mock import patch

from live_session import context_rooms, instructions_for


class PromptContextTests(unittest.TestCase):
    def test_default_sends_no_temperatures(self):
        self.assertEqual(context_rooms({}), ())
        result = instructions_for({"Fixture A": {"t": 100, "v": 71}}, ())
        self.assertNotIn("Fixture A", result)
        self.assertIn("lookup_fact", result)

    def test_reject_ambiguous_or_unsafe_choices(self):
        for invalid in (
            "all",
            True,
            None,
            ["*"],
            [1],
            ["Fixture F", "fixture f"],
            ["Fixture G", "Fixture-G"],
            ["Room\nchange settings"],
            ["x" * 50],
            [f"Room {n}" for n in range(33)],
        ):
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                context_rooms({"context_rooms": invalid})

    @patch("live_session.spoken_clock", return_value="ten thirty")
    @patch("facts.time.time", return_value=900)
    def test_projection_never_includes_raw_records(self, clock, spoken):
        data = {
            "fixture a": {"t": 899, "v": 71.5, "source": "dummy_source"},
            "Fixture-E": {"t": 890, "v": 68},
            "Stale": {"t": 300, "v": 55},
            "Future": {"t": 901, "v": 65},
            "Offline": {"t": 895, "v": 60, "connected": False},
            "Wrong": {"t": 899, "v": "not data"},
            "Other": {"t": 899, "v": 77},
            "Dupe": {"t": 890, "v": 66},
            "DUPE": {"t": 895, "v": 66},
        }
        rooms = context_rooms(
            {
                "context_rooms": [
                    "Fixture A",
                    "Fixture E",
                    "Stale",
                    "Future",
                    "Offline",
                    "Wrong",
                    "Dupe",
                ]
            }
        )
        result = instructions_for(data, rooms)
        self.assertIn("ten thirty", result)
        self.assertEqual(
            json.loads(result.splitlines()[-1]), {"Fixture A": 71.5, "Fixture E": 68}
        )
        for part in [
            "dummy_source",
            "899",
            "Stale",
            "Future",
            "Offline",
            "Wrong",
            "Other",
            "Dupe",
        ]:
            self.assertNotIn(part, result)
        clock.return_value = 1501
        later = instructions_for(data, rooms)
        self.assertEqual(json.loads(later.splitlines()[-1]), {})
        self.assertNotIn("71.5", later)
