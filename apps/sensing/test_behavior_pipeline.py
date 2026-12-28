"""Cross-check simulation, real frame diagnostics and evaluation without a service."""

import unittest
from unittest.mock import patch

import av
from PIL import Image

from apps.sensing.behavior.adapter import analyze
from apps.sensing.behavior.engine import Stamp, infer
from apps.sensing.behavior.evaluate import Reference, evaluate, score
from apps.sensing.behavior.scenes import Scene, observe


class PipelineTest(unittest.TestCase):
    def test_frame_gate_and_freeze(self):
        stamp = Stamp(t=0, received=0, seq=1, session=1, view="A")
        frozen = [Image.new("L", (100, 100), 80)] * 9
        with patch(
            "apps.sensing.behavior.adapter.measure_frames", side_effect=AssertionError
        ):
            self.assertIsNone(analyze(frozen, stamp))
            self.assertIsNone(analyze(frozen, stamp, enabled=1))
        self.assertEqual(
            analyze(frozen, stamp, enabled=True, simulation=True).status, "frozen"
        )

    def test_ordinary_path_never_decodes_behavior(self):
        from apps.sensing.behavior.shapes import render

        frames = render(
            seed=55,
            view=0,
            support="held",
            eyes="closed",
            moving=False,
            rocking=True,
            object_kind="bottle",
            touching=True,
            rhythm=True,
            cover="clear",
        )
        decoded = [av.VideoFrame.from_image(f.convert("RGB")) for f in frames]
        events = []
        for i in range(4):
            stamp = Stamp(t=i * 10, received=i * 10, seq=i, session=1, view="A")
            e = analyze(decoded, stamp, enabled=True)
            self.assertGreater(e.motion, 0)
            self.assertIsNone(e.present)
            events.append(e)
        self.assertFalse(infer(events, as_of=30)["intervals"])

    def test_pixels_required_and_shift_invariance(self):
        session = (Scene(4, "held", "closed", "bottle", True, True, rocking=True),)
        report = infer(observe(session, seed=218), as_of=30)
        self.assertEqual(len(report["intervals"]), 2)
        shifted = infer(
            observe((Scene(3, present=False),) + session, seed=838), as_of=60
        )
        for a, b in zip(report["rows"], shifted["rows"][3:], strict=True):
            self.assertEqual(a | {"t": b["t"]}, b)
        with patch("apps.sensing.behavior.scenes.render", return_value=[]):
            self.assertFalse(infer(observe(session, seed=218), as_of=30)["intervals"])

    def test_holdout_and_abstention_cost(self):
        result = evaluate()
        for axis in ("sleep", "feed"):
            baseline = result["abstain"][axis]
            self.assertEqual(baseline["ticks"], baseline["wrong_or_unknown"])
            self.assertEqual(baseline["matched"], 0)
            fused = result["AB"][axis]
            for other in ("A", "B", "abstain"):
                self.assertLess(
                    fused["wrong_or_unknown"], result[other][axis]["wrong_or_unknown"]
                )
            self.assertEqual(fused["false_positive_ticks"], 6)
            self.assertGreater(fused["abstained"], 0)
        self.assertEqual(result["AB"]["feed"]["matched"], 3)
        self.assertGreater(result["AB"]["sleep"]["missed_events"], 0)
        self.assertGreater(result["AB"]["sleep"]["extra_events"], 0)
        self.assertGreater(result["AB"]["feed"]["mean_start_error_s"], 0)
        for kind in ("breast", "bottle", "uncertain"):
            self.assertGreater(result["AB"]["method_ticks"][f"{kind} -> {kind}"], 0)

    def test_false_positive_and_mistimed_bout(self):
        events = observe(
            (
                Scene(4, "held", "closed", "bottle", True, True),
                Scene(3),
                Scene(3, "held", "open", "bottle", True, True),
            ),
            seed=711,
        )
        scored = score(infer(events, as_of=90), Reference((), ((1, 3, "breast"),)))
        self.assertEqual(scored["feed"]["extra_events"], 1)
        self.assertEqual(scored["feed"]["mean_start_error_s"], 10)
        self.assertEqual(scored["feed"]["mean_end_error_s"], 10)
        self.assertEqual(scored["feed"]["false_positive_ticks"], 5)
        self.assertEqual(
            scored["method_ticks"], {"breast -> bottle": 2, "none -> bottle": 5}
        )
        self.assertEqual(scored["sleep"]["extra_events"], 1)

    def test_generic_patch_tracking_removes_shared_motion_or_abstains(self):
        from PIL import ImageDraw

        from apps.sensing.behavior.vision import Regions

        stamp = Stamp(t=0, received=0, seq=0, session=0, view="B")

        def block(dx, relative):
            frame = Image.new("L", (96, 80), 20)
            draw = ImageDraw.Draw(frame)
            for x, y in [(25 + dx, 25), (66 + dx + relative, 55)]:
                draw.rectangle((x - 4, y - 4, x + 4, y + 4), fill=200)
                draw.line((x - 3, y + 2, x + 3, y - 3), fill=70)
            return frame

        for shift in (0, 3):
            frames = [block(0, 0), block(-3, shift), block(2, 0)]
            e = analyze(
                frames, stamp, enabled=True, regions=Regions((25, 25), (66, 55))
            )
            self.assertEqual(e.relative_travel_px, shift)
            self.assertIsNone(e.relative_motion)
            self.assertIsNone(e.present)
        for anchor in [(1, 1), (65, 25), (25, 25)]:
            bad = analyze(
                frames, stamp, enabled=True, regions=Regions((25, 25), anchor)
            )
            self.assertIsNone(bad.relative_travel_px)

    def test_no_source_or_media_in_export(self):
        import json
        import re

        from apps.sensing.behavior.__main__ import dashboard

        with (
            patch("socket.socket", side_effect=AssertionError),
            patch("av.open", side_effect=AssertionError),
            patch.object(Image.Image, "save", side_effect=AssertionError),
        ):
            html = dashboard()
        self.assertNotRegex(
            html.lower(),
            r"https?://|rtsp:|data:image|<img|<video|<audio|localstorage|indexeddb|fetch\(",
        )
        match = re.search(
            r'<script id="data" type="application/json">(.*?)</script>', html
        )
        self.assertIsNotNone(match)
        data = json.loads(match.group(1))
        self.assertEqual(set(data), {"rows", "step", "intervals"})
        for row in data["rows"]:
            self.assertEqual(
                set(row),
                {
                    "t",
                    "health",
                    "sleep",
                    "feed",
                    "method",
                    "support",
                    "reasons",
                    "views",
                    "visibility",
                },
            )
            self.assertTrue(all(set(view) == {"view", "cues"} for view in row["views"]))
