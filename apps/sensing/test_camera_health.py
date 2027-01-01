"""Offline acquisition-time regression cases for the camera bench."""

import json
import unittest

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
        self.assertIn("default-src 'none'", html)
