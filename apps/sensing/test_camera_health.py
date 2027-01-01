"""Offline acquisition-time regression cases for the camera bench."""

import json
import unittest
from typing import cast

from apps.sensing.cameras.health import LIMIT_MS, Frame, Track, render, replay


class CameraHealthTest(unittest.TestCase):
    def test_restart_then_delayed_unique_frames(self) -> None:
        track = Track("e331")
        track.sample(100, Frame("e331", 1, 0))
        track.restart(500)
        self.assertIsNone(track.sample(500)["evidence"])
        track.sample(1100, Frame("e331", 2, 1000))
        self.assertEqual(track.sample(3000)["state"], "stale")
        for receipt, epoch, acquired, reason in [
            (3200, 1, 400, "Wrong source or epoch"),
            (3250, 2, 800, "Out of order"),
            (3300, 2, 1200, "Arrived expired"),
        ]:
            sample = track.sample(receipt, Frame("e331", epoch, acquired))
            self.assertEqual(sample["state"], "stale")
            self.assertEqual(sample["age_ms"], receipt - 1000)
            self.assertEqual(sample["evidence"], "sim:e331:2:1000")
            arrival = sample["arrival"]
            assert arrival
            self.assertEqual(arrival["rejected"], reason)
        self.assertEqual(track.sample(4100, Frame("e331", 2, 4000))["state"], "fresh")

    def test_boundary_and_bad_clocks(self) -> None:
        track = Track("tele")
        track.sample(100, Frame("tele", 1, 0))
        self.assertEqual(track.sample(LIMIT_MS - 21)["state"], "fresh")
        self.assertEqual(track.sample(LIMIT_MS - 20)["state"], "unknown")
        for frame in [
            Frame("wide", 1, 1900), Frame("tele", 2, 1900),
            Frame("tele", 1, 2100), Frame("tele", 1, 1900, uncertainty_ms=-1),
            Frame("tele", 1, 1900, uncertainty_ms=1900),
        ]:
            self.assertEqual(track.sample(2000, frame)["state"], "stale")

    def test_replay(self) -> None:
        steps = replay()
        self.assertEqual(steps, replay())
        by_time = {step["at_ms"]: {v["source"]: v for v in step["views"]} for step in steps}
        self.assertEqual(list(by_time), sorted(by_time))
        self.assertEqual(by_time[2100]["c120"]["scene"], "Empty scene")
        self.assertEqual(by_time[5100]["c120"]["acquired_ms"], 5000)
        self.assertEqual(by_time[6100]["c120"]["state"], "unknown")
        for time in (3100, 3200, 3250, 3300):
            self.assertEqual(by_time[time]["e331"]["state"], "stale")
            self.assertIn("cause unknown", by_time[time]["e331"]["gap"])
        for key in ("wide", "tele"):
            self.assertIn("Shared device", by_time[8100][key]["gap"])
            self.assertEqual(by_time[8100][key]["scene"], "Unknown scene")
            self.assertEqual(by_time[10100][key]["state"], "fresh")
        self.assertEqual(by_time[9100]["wide"]["state"], "fresh")
        self.assertEqual(by_time[9100]["tele"]["state"], "stale")

    def test_embedded_checkpoints(self) -> None:
        html = render()
        trace = html.split("const [steps, previews] = ")[1].split(";", 1)[0]
        steps, previews = json.loads(trace)
        self.assertEqual(steps, replay())
        self.assertEqual(set(previews), {
            v["evidence"] for step in steps for v in step["views"] if v["state"] == "fresh"
        })
        self.assertNotIn("sim:e331:2:1200", previews)
        self.assertNotIn("sim:wide:1:7120", previews)
        self.assertIn("default-src 'none'", html)

    def test_revised_offset_cannot_revive_old_source(self) -> None:
        for source in (3000, 2999):
            with self.subTest(source=source):
                track = Track("wide")
                track.sample(1100, Frame("wide", 1, 3000, offset_ms=2000))
                self.assertEqual(track.sample(3000)["state"], "stale")
                sample = track.sample(3100, Frame("wide", 1, source, offset_ms=100))
                self.assertEqual(sample["state"], "stale")
                self.assertEqual(sample["age_ms"], 2100)
        track = Track("wide")
        track.sample(1100, Frame("wide", 1, 1000))
        for offset in (100, 101):
            sample = track.sample(1200, Frame("wide", 1, 1100, offset_ms=offset))
            self.assertEqual(sample["evidence"], "sim:wide:1:1000")

    def test_outage_requires_provably_later_acquisition(self) -> None:
        track = Track("wide")
        track.sample(100, Frame("wide", 1, 0))
        track.start_outage(1000)
        for acquired in (900, 1000, 1019, 1020):
            sample = track.sample(2000, Frame("wide", 1, acquired))
            self.assertEqual(sample["state"], "stale")
            self.assertEqual(sample["outage_ms"], 1000)
            self.assertIn("Shared device", sample["gap"])
        recovered = track.sample(2100, Frame("wide", 1, 1021))
        self.assertEqual(recovered["state"], "fresh")
        self.assertIsNone(recovered["outage_ms"])

    def test_uncertainty_is_not_an_outage_cause(self) -> None:
        track = Track("tele")
        track.sample(100, Frame("tele", 1, 0))
        self.assertIn("uncertainty", track.sample(1990)["gap"])
        self.assertIn("cause unknown", track.sample(2100)["gap"])

    def test_invalid_clock_does_not_mutate_history(self) -> None:
        track = Track("wide")
        track.sample(100, Frame("wide", 1, 90))
        for now in (89, -1, True, 100.5, float("nan"), float("inf"), 2**53):
            with self.subTest(now=now), self.assertRaises(ValueError):
                track.sample(cast(int, now))
        with self.assertRaises(ValueError):
            track.restart(99)
        with self.assertRaises(ValueError):
            track.start_outage(99)
        self.assertEqual(track.sample(100)["age_ms"], 10)

    def test_invalid_frame_fields_never_become_evidence(self) -> None:
        for field in ("epoch", "source_ms", "offset_ms", "uncertainty_ms"):
            for bad in (True, False, None, 1.5, float("nan"), float("inf"), 2**53):
                with self.subTest(field=field, bad=bad):
                    fields = {"epoch": 1, "source_ms": 100, field: cast(int, bad)}
                    sample = Track("tele").sample(200, Frame("tele", **fields))
                    self.assertIsNone(sample["evidence"])
                    self.assertEqual(sample["arrival"], {"rejected": "Invalid timing fields"})
                    json.dumps(sample, allow_nan=False)
        for frame in (
            Frame("tele", 1, -1, -20),
            Frame("tele", 1, 100, uncertainty_ms=-1),
            Frame("tele", 1, 100, offset_ms=101),
            Frame("tele", 0, 100),
        ):
            self.assertIsNone(Track("tele").sample(200, frame)["evidence"])

    def test_resync_and_outage_are_explicit(self) -> None:
        step = next(step for step in replay() if step["at_ms"] == 7100)
        self.assertIn("resync", step["title"].lower())
        views = {v["source"]: v for v in step["views"]}
        fixed = views["c120"]
        self.assertEqual(fixed["state"], "fresh")
        self.assertEqual(fixed["uncertainty_ms"], 20)
        arrival = fixed["arrival"]
        assert arrival
        self.assertEqual(arrival["offset_ms"], 0)
        for key in ("wide", "tele"):
            self.assertEqual(views[key]["outage_ms"], 7100)
