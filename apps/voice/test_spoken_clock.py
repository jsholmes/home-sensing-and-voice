"""The clock has separate machine and spoken representations."""

import datetime as dt
import json
import unittest

from facts import function_outputs, lookup_fact


class ClockTests(unittest.TestCase):
    def test_clock_delivery_contains_only_spoken_words(self):
        for hour, minute, expected in [
            (0, 0, "midnight"),
            (12, 0, "noon"),
            (0, 9, "twelve oh nine"),
            (15, 5, "three oh five"),
            (2, 0, "two o'clock"),
            (16, 12, "four twelve"),
            (22, 58, "ten fifty-eight"),
        ]:
            now = dt.datetime(2031, 2, 3, hour, minute, 23).astimezone().timestamp()
            call = dict(
                type="function_call",
                status="completed",
                name="lookup_fact",
                call_id="c1",
                arguments='{"kind":"local_time"}',
            )
            from unittest.mock import patch

            with patch("facts.time.time", return_value=now):
                obj = json.loads(function_outputs({}, [call])[0]["output"])
            self.assertEqual(obj, {"status": "ok", "value": expected})
            self.assertEqual(
                lookup_fact({}, {"kind": "local_time"}, now=now).units, "ISO8601"
            )
