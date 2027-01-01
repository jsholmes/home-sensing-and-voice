import json
import re
import unittest

from apps.sensing.doorway import activations
from apps.sensing.radar.__main__ import page
from apps.sensing.radar.scenes import (
    SCENES,
    STILL,
    cloud,
    in_zone,
    payload,
    rehearse,
    replay,
    zone_stream,
)
from apps.sensing.radar.stream import Point, Receiver


def frame(seq: int, at: int, *points: object, session: str = "run-1") -> dict:
    return {"session": session, "seq": seq, "acquired_ms": at, "points": list(points)}


P = {"x": 0.1, "y": 3.0, "z": 1.0}
BY_KEY = {scene.key: scene for scene in SCENES}


class StaleOrEmptyTest(unittest.TestCase):
    def test_empty_stale_and_missing_are_different(self) -> None:
        # The last frame has no points, so a point count cannot tell these apart.
        rx = Receiver()
        self.assertEqual((rx.view(0).status, rx.view(0).current), ("missing", None))
        rx.receive(frame(0, 0), 50)
        fresh, edge, stale = rx.view(250), rx.view(1000), rx.view(1001)
        self.assertEqual((fresh.status, fresh.current), ("empty", ()))
        self.assertEqual((edge.status, edge.current), ("empty", ()))
        self.assertEqual((stale.status, stale.current), ("stale", None))

    def test_old_points_are_not_current(self) -> None:
        rx = Receiver()
        rx.receive(frame(0, 0, P), 50)
        self.assertEqual(len(rx.view(250).current or ()), 1)
        self.assertEqual((rx.view(5000).status, rx.view(5000).current), ("stale", None))


class ReceiverTest(unittest.TestCase):
    def setUp(self) -> None:
        self.rx = Receiver()
        self.assertEqual(self.rx.receive(frame(4, 1000, P), 1050), "accepted")

    def test_one_invalid_point_rejects_the_whole_frame(self) -> None:
        bad: list[object] = [
            {**P, "x": float("nan")}, {**P, "x": float("inf")}, {**P, "x": 3.01},
            {**P, "y": -0.01}, {**P, "z": 3.01}, {**P, "x": True}, {**P, "x": "0.1"},
            {**P, "x": None}, {"x": 0.1, "y": 3.0}, {**P, "w": 1.0}, None, [0.1, 3, 1],
        ]  # fmt: skip
        for point in bad:
            self.assertEqual(
                self.rx.receive(frame(5, 1250, P, point), 1300), "rejected", point
            )
        self.assertEqual(self.rx.rejected, len(bad))
        self.assertEqual(self.rx.view(2000).age_ms, 1000)  # Freshness did not move
        # The rejected number shows up as skipped once a later frame is accepted.
        self.rx.receive(frame(6, 1500, P), 1550)
        self.assertEqual(self.rx.skipped, 1)

    def test_bounds_are_inclusive(self) -> None:
        corners = [{"x": -3, "y": 0, "z": 0}, {"x": 3.0, "y": 6.0, "z": 3.0}]
        self.assertEqual(self.rx.receive(frame(5, 1250, *corners), 1300), "accepted")

    def test_malformed_frames_are_never_read_as_empty(self) -> None:
        missing = frame(5, 1250)
        del missing["points"]
        for payload_ in (
            missing, None, {}, [], frame(-1, 1250), {**frame(5, 1250), "seq": True},
            {**frame(5, 1250), "points": None}, frame(5, 1250, session=""),
            frame(5, 1250, *[P] * 257), frame(5, 1301),  # Taken after it arrived
        ):  # fmt: skip
            self.assertEqual(self.rx.receive(payload_, 1300), "rejected")
        self.assertEqual(self.rx.view(1300).status, "points")

    def test_drops_are_counted_without_inventing_frames(self) -> None:
        self.rx.receive(frame(8, 2000, P), 2050)
        self.assertEqual((self.rx.skipped, self.rx.restarts), (3, 0))

    def test_delay_ages_from_acquisition(self) -> None:
        self.assertEqual(self.rx.receive(frame(5, 1250, P), 3000), "accepted")
        self.assertEqual(self.rx.view(3000).status, "stale")

    def test_duplicates_and_reordered_frames_change_nothing(self) -> None:
        for old in (frame(4, 1000), frame(3, 750), frame(3, 1250), frame(5, 1000)):
            self.assertEqual(self.rx.receive(old, 1300), "late")
        self.assertEqual((self.rx.late, self.rx.view(1300).status), (4, "points"))

    def test_restart_accepts_sequence_zero_and_retires_the_old_session(self) -> None:
        first = frame(0, 2000, session="run-2")
        self.assertEqual(self.rx.receive(first, 2050), "accepted")
        self.assertEqual((self.rx.restarts, self.rx.skipped), (1, 0))
        self.assertEqual(self.rx.receive(frame(9, 2250), 2300), "late")
        # An unseen session older than the accepted frame is not a restart.
        self.assertEqual(self.rx.receive(frame(0, 1500, session="run-0"), 2300), "late")
        self.assertEqual(self.rx.restarts, 1)


class SceneTest(unittest.TestCase):
    def statuses(self, key: str) -> list[tuple[float, str]]:
        ticks = replay(BY_KEY[key])[1]
        return [
            (i / 4, t["status"])
            for i, t in enumerate(ticks)
            if not i or t["status"] != ticks[i - 1]["status"]
        ]

    def test_status_changes_in_every_scene(self) -> None:
        start = [(0.0, "missing"), (0.25, "points")]
        for key, rest in {
            "walk": [],
            "empty": [(4.25, "empty"), (10.0, "stale")],
            "dropped": [(7.5, "stale"), (9.5, "points")],
            "delayed": [(7.0, "stale"), (9.5, "points")],
            "restarted": [(7.25, "stale"), (8.25, "points")],
            "invalid": [(7.5, "stale"), (9.0, "points")],
        }.items():
            self.assertEqual(self.statuses(key), start + rest, key)
        self.assertEqual(self.statuses("missing"), [(0.0, "missing")])

    def test_counters_explain_each_fault(self) -> None:
        names = ("skipped", "late", "rejected", "restarts")
        for key, expected in {
            "walk": (0, 0, 0, 0), "dropped": (13, 0, 0, 0), "delayed": (5, 5, 0, 0),
            "restarted": (0, 0, 0, 1), "invalid": (9, 0, 9, 0),
        }.items():  # fmt: skip
            last = replay(BY_KEY[key])[1][-1]
            self.assertEqual(tuple(last[n] for n in names), expected, key)

    def test_walker_crosses_the_doorway_and_the_still_target_stays(self) -> None:
        def near(at: int) -> bool:
            return any(in_zone(Point(**p)) for p in cloud(at))

        self.assertEqual([near(t) for t in (6000, 8000, 10_000)], [False, True, False])
        for at in range(0, 16_001, 250):
            still = [p for p in cloud(at) if p["x"] > 1.2]
            self.assertEqual(len(still), 5)
            for p in still:
                self.assertLess(abs(p["x"] - STILL[0]) + abs(p["y"] - STILL[1]), 0.25)

    def test_doorway_scorer_keeps_lost_coverage_separate(self) -> None:
        self.assertEqual(
            {s.key: rehearse(s, replay(s)[1]) for s in SCENES},
            {"walk": "found", "empty": "none", "dropped": "lost", "delayed": "lost",
             "restarted": "lost", "invalid": "lost", "missing": "lost"},
        )  # fmt: skip

    def test_restart_without_silence_is_not_an_activation(self) -> None:
        ticks = [{"zone": "on" if i > 8 else "off", "restarts": 0} for i in range(65)]
        self.assertEqual(activations(zone_stream(ticks)), [3])
        for tick in ticks[9:]:
            tick["restarts"] = 1
        self.assertEqual(activations(zone_stream(ticks)), [])

    def test_gap_between_whole_seconds_still_reaches_the_scorer(self) -> None:
        ticks = [{"zone": "off", "restarts": 0} for _ in range(65)]
        ticks[10]["zone"] = "unavailable"
        self.assertIn((3, "unavailable"), zone_stream(ticks))


class PageTest(unittest.TestCase):
    def test_page_is_labelled_deterministic_and_self_contained(self) -> None:
        html = page()
        self.assertEqual(html, page())
        self.assertIn("<strong>Simulation.</strong> Every point is invented.", html)
        self.assertIn("default-src 'none'", html)
        self.assertNotRegex(html, r"__(CSS|JS|DATA)__|<link|(src|href)=|fetch\(")
        found = re.search(r'type="application/json">(.*?)</script>', html, re.S)
        assert found is not None
        self.assertEqual(
            json.loads(found[1]), json.loads(json.dumps(payload(), allow_nan=False))
        )


if __name__ == "__main__":
    unittest.main()
