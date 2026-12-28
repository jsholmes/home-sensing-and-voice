import unittest

from apps.sensing.behavior.engine import Evidence, infer


def sample(i, **changes):
    values = {
        "t": i * 10,
        "received": i * 10,
        "view": "A",
        "session": 0,
        "seq": i,
        "present": True,
        "eye_open": False,
        "relative_motion": False,
        "held": True,
        "contact": True,
        "rhythm": True,
        "bottle_shape": True,
        "pacifier": False,
    }
    return Evidence(**(values | changes))


class ReplayTest(unittest.TestCase):
    def test_simultaneous_axes_and_censored_start(self):
        items = [sample(i) for i in range(4)]
        result = infer(items, as_of=30)
        row = result["rows"][2]
        self.assertEqual(
            (row["support"], row["sleep"], row["feed"], row["method"]),
            ("held", "asleep", "active", "bottle"),
        )
        self.assertEqual(len(result["intervals"]), 2)
        self.assertIsNone(result["intervals"][0]["onset"][0])
        self.assertIsNone(result["intervals"][0]["offset"][1])
        self.assertEqual(infer(items, as_of=0)["rows"][0]["sleep"], "unknown")

    def test_decoys_and_method_independence(self):
        for cues, expected in [
            ({"contact": False}, ("none", "unknown")),
            ({"rhythm": False}, ("unknown", "unknown")),
            ({"pacifier": True, "bottle_shape": False}, ("none", "unknown")),
            ({"pacifier": None}, ("unknown", "unknown")),
            ({"rhythm": None}, ("unknown", "unknown")),
            ({"contact": None}, ("unknown", "unknown")),
            ({"bottle_shape": None}, ("active", "uncertain")),
            ({"bottle_shape": False, "breast_shape": True}, ("active", "breast")),
            ({"breast_shape": True}, ("active", "uncertain")),
            ({"held": False, "in_crib": True}, ("active", "bottle")),
        ]:
            with self.subTest(**cues):
                rows = infer([sample(i, **cues) for i in range(3)], as_of=20)["rows"]
                self.assertEqual((rows[0]["feed"], rows[0]["method"]), expected)

    def test_no_cross_view_construction_or_double_count(self):
        events = [
            e
            for i in range(4)
            for e in (
                sample(i, contact=None, eye_open=None),
                sample(i, view="B", rhythm=None, relative_motion=None),
            )
        ]
        row = infer(events, as_of=30)["rows"][2]
        self.assertEqual((row["feed"], row["sleep"]), ("unknown", "unknown"))
        self.assertFalse(
            infer([sample(0), sample(0, view="B")] * 8, as_of=0)["intervals"]
        )

    def test_replay_order_late_and_disagreement(self):
        events = [sample(i) for i in range(4)]
        late = sample(
            2,
            received=24,
            view="B",
            eye_open=True,
            bottle_shape=False,
            breast_shape=True,
            held=False,
            in_crib=True,
        )
        self.assertEqual(infer(events, as_of=22), infer(events + [late], as_of=22))
        shuffled = list(reversed([late] + events * 2))
        report = infer(shuffled, as_of=30)
        self.assertEqual(report, infer(events + [late], as_of=30))
        row = report["rows"][2]
        self.assertEqual(
            (row["feed"], row["method"], row["sleep"], row["support"]),
            ("active", "uncertain", "unknown", "unknown"),
        )
        for bad in [sample(2, contact=False), sample(2, seq=8)]:
            row = infer(events + [bad], as_of=30)["rows"][2]
            self.assertEqual(row["health"], "offline")

    def test_silence_empty_stale_frozen_and_restart(self):
        for bad in [
            [],
            [sample(3, received=40)],
            [sample(3, status="frozen")],
            [sample(3, present=False)],
            [sample(3, present=None)],
            [sample(3, uncertainty_ms=501)],
            [sample(3, received=29)],
            [sample(3, seq=1)],
            [sample(3, status="offline")],
        ]:
            rows = infer([sample(i) for i in range(3)] + bad, as_of=40)["rows"]
            for r in rows[3:]:
                self.assertEqual((r["sleep"], r["feed"]), ("unknown", "unknown"))
        for changed in [{"session": 1}, {"view": "B"}]:
            events = [sample(i, **(changed if i >= 3 else {})) for i in range(6)]
            result = infer(events, as_of=50)
            self.assertEqual(len(result["intervals"]), 4)
            self.assertIsNone(result["intervals"][0]["offset"][1])
            self.assertIsNone(result["intervals"][-1]["onset"][0])

    def test_supported_handoff_and_gaps(self):
        events = [
            sample(i, view=v, crossing=i == 3, held=i < 3, in_crib=i > 3)
            for i in range(7)
            for v in ("A", "B")
            if (v == "A" and i <= 3) or (v == "B" and i >= 3)
        ]
        result = infer(events, as_of=60)
        self.assertEqual(len(result["intervals"]), 2)
        self.assertEqual(result["rows"][3]["support"], "transfer")
        interrupted = infer([e for e in events if e.t != 30], as_of=60)
        self.assertEqual(len(interrupted["intervals"]), 4)
        self.assertEqual(interrupted["rows"][3]["health"], "offline")

    def test_bounds_and_brief_motion(self):
        events = [
            sample(i, eye_open=i < 2 or i >= 5, relative_motion=i == 7)
            for i in range(8)
        ]
        (nap,) = [
            x for x in infer(events, as_of=70)["intervals"] if x["axis"] == "sleep"
        ]
        self.assertEqual(
            (nap["onset"], nap["offset"], nap["confirmed"]), ([10, 20], [40, 50], 40)
        )
        for cues, sleep in [
            ({"eye_open": True}, "awake"),
            ({"relative_motion": True}, "unknown"),
            ({"eye_open": None}, "unknown"),
        ]:
            rows = infer([sample(i, **cues) for i in range(3)], as_of=20)["rows"]
            self.assertEqual(rows[-1]["sleep"], sleep)

    def test_closed_input(self):
        for change in [
            {"sleep": "asleep"},
            {"rhythm": 1},
            {"view": "private"},
            {"t": 7},
            {"session": -1},
            {"seq": True},
        ]:
            with self.assertRaises(ValueError):
                sample(0, **change)
        with self.assertRaises(ValueError):
            infer([], as_of=86400)

    def test_no_transition_bound_from_unconfirmed_wake(self):
        result = infer(
            [sample(i, eye_open=i == 3, received=i * 10 + 2) for i in range(7)],
            as_of=62,
        )
        naps = [e for e in result["intervals"] if e["axis"] == "sleep"]
        self.assertIsNone(naps[0]["offset"][1])
        self.assertIsNone(naps[1]["onset"][0])
        self.assertEqual(naps[0]["confirmed"], 22)

    def test_redelivery_and_late_agreement(self):
        events = [sample(i) for i in range(6)]
        for receipt in (22, 55):
            self.assertEqual(
                infer(events, as_of=59),
                infer([sample(2, received=receipt)] + events, as_of=59),
            )
        later = events + [sample(2, view="B", received=29)]
        self.assertEqual(infer(later, as_of=29)["intervals"][0]["confirmed"], 20)

    def test_partial_method_conflict_and_exclusion(self):
        events = [
            e
            for i in range(4)
            for e in (
                sample(i),
                sample(i, view="B", bottle_shape=None, breast_shape=True, rhythm=None),
            )
        ]
        row = infer(events, as_of=30)["rows"][1]
        self.assertEqual(row["method"], "uncertain")
        self.assertIn("Conflicting method cues", row["reasons"])
        events = [sample(i, bottle_shape=False, breast_shape=False) for i in range(4)]
        self.assertEqual(infer(events, as_of=30)["rows"][0]["feed"], "unknown")

    def test_input_quality_and_zero_boundary(self):
        for status in ("poor", "frozen"):
            self.assertEqual(
                infer([sample(0, status=status)], as_of=0)["rows"][0]["health"],
                "degraded",
            )
        events = [sample(i, contact=i < 2, uncertainty_ms=200) for i in range(4)]
        feed = next(
            e for e in infer(events, as_of=30)["intervals"] if e["axis"] == "feed"
        )
        self.assertEqual(feed["offset"], [9, 21])
        self.assertEqual(feed["onset"], [None, 1])

    def test_confirmation_uses_receipt_not_observation_time(self):
        events = [sample(i, received=i * 10 + 9) for i in range(3)]
        for now, expected in [
            (18, {}),
            (19, {"feed": 19}),
            (28, {"feed": 19}),
            (29, {"feed": 19, "sleep": 29}),
        ]:
            report = infer(events, as_of=now)
            self.assertEqual(
                {x["axis"]: x["confirmed"] for x in report["intervals"]}, expected
            )
            for interval in report["intervals"]:
                self.assertEqual(interval["onset"], [None, 0])
                self.assertLessEqual(interval["confirmed"], now)
        self.assertEqual(infer(events, as_of=28)["rows"][-1]["sleep"], "unknown")

    def test_mixed_views_wait_for_contributing_receipt(self):
        # B at t=20 arrives first, but only A overlaps the previous view.
        events = [sample(i, received=10 * i + 9) for i in range(3)] + [
            sample(2, view="B")
        ]
        self.assertFalse(
            any(e["axis"] == "sleep" for e in infer(events, as_of=28)["intervals"])
        )
        self.assertEqual(infer(events, as_of=29)["intervals"][0]["confirmed"], 29)
        # When both views bridge the handoff, B can confirm earlier.
        events.append(sample(1, view="B", received=15))
        at_20 = infer(events, as_of=20)
        self.assertEqual(
            {e["axis"]: e["confirmed"] for e in at_20["intervals"]},
            {"sleep": 20, "feed": 19},
        )
        self.assertEqual(infer(events, as_of=29)["intervals"], at_20["intervals"])

    def test_unconfirmed_opposite_cannot_bound_either_axis(self):
        events = [sample(i, eye_open=i == 3, contact=i != 3) for i in range(7)]
        for axis in ("sleep", "feed"):
            left, right = [
                e for e in infer(events, as_of=60)["intervals"] if e["axis"] == axis
            ]
            self.assertIsNone(left["offset"][1])
            self.assertIsNone(right["onset"][0])
            self.assertEqual(infer(events, as_of=30)["rows"][3][axis], "unknown")

    def test_conflict_breaks_method_confirmation(self):
        events = [sample(i) for i in range(5)]
        events.extend(
            [
                sample(i, view="B", breast_shape=True, bottle_shape=None, rhythm=None)
                for i in (1, 3)
            ]
        )
        rows = infer(events, as_of=40)["rows"]
        self.assertTrue(
            all(r["feed"] == "active" and r["method"] == "uncertain" for r in rows)
        )
