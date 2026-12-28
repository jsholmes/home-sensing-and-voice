"""Purely synthetic calibration, counterfactuals and end-to-end checks."""

import inspect
import pickle
import unittest
from dataclasses import replace
from unittest.mock import patch

import av
from PIL import Image

from apps.sensing.behavior.calibration import Layout, fit, predict
from apps.sensing.behavior.engine import Stamp, infer
from apps.sensing.behavior.learned_demo import (
    FIRST,
    REFERENCES,
    SECOND,
    comparison,
    controls,
    query,
    train,
)
from apps.sensing.behavior.textiles import (
    TIMES,
    Arrangement,
    examples,
    layout,
    pictures,
)


def classify(model, frames, *, session=51, view="A", at=0):
    stamp = Stamp(t=at, received=at, seq=at, session=session, view=view)
    return predict(model, frames, stamp, frame_ms=TIMES, enabled=True)


def scene(**changes):
    return pictures(Arrangement(**changes), view="A", session=51, seed=9753)


class CalibrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.models = train()
        cls.model = cls.models["A"]

    def test_no_consumption_before_gate_or_uncalibrated(self):
        class Trap:
            def __iter__(self):
                raise AssertionError("read before opt-in")

        stamp = Stamp(t=0, received=0, session=12, seq=0, view="A")
        for enabled in (False, 1, "true"):
            self.assertIsNone(fit(layout("A"), Trap(), enabled=enabled))
            self.assertIsNone(
                predict(self.model, Trap(), stamp, frame_ms=TIMES, enabled=enabled)
            )
        for bad in (None, "model", object()):
            self.assertEqual(classify(bad, Trap()).status, "poor")
        with self.assertRaises(TypeError):
            pickle.dumps(self.model)

    def test_group_balance_and_invalid_reviews(self):
        first = next(examples("A"))
        with self.assertRaises(ValueError):
            fit(layout("A"), [first], enabled=True)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            fit(layout("A"), [first, replace(first, session=92)], enabled=True)
        for label in ("asleep", "method", "active", "identity"):
            with self.assertRaisesRegex(ValueError, "invalid"):
                fit(
                    layout("A"),
                    [replace(first, cues=first.cues | {label: True})],
                    enabled=True,
                )
        for invalid in ((0, 0, 15, 50), (-1, 0, 60, 60), (0, 0, 300, 50)):
            with self.assertRaises(ValueError):
                Layout("A", (192, 144), {"present": invalid})
        with self.assertRaises(ValueError):
            replace(
                layout("A"),
                boxes=layout("A").boxes | {"breast_shape": layout("A").boxes["held"]},
            )

    def test_training_copies_and_incompatible_input(self):
        training = next(examples("A")).frames
        copies = [frame.copy() for frame in training]
        for i, frame in enumerate(copies):
            frame.putpixel((32, 32), (12, 12, 12))
            frame.info["seq"] = i
        for frames in (
            training,
            copies,
            scene()[:-1],
            ["file"] * 9,
            [Image.new("L", (80, 80))] * 9,
        ):
            self.assertEqual(classify(self.model, frames).status, "poor")
        self.assertEqual(classify(self.model, scene(), session=2).status, "poor")
        self.assertEqual(classify(self.model, scene(), view="B").status, "poor")
        self.assertEqual(
            predict(
                self.model,
                scene(),
                Stamp(t=0, received=0, session=99, view="A", seq=0),
                frame_ms=TIMES[:-1] + (901,),
                enabled=True,
            ).status,
            "poor",
        )
        self.assertFalse(any(controls(self.model).values()))

    def test_relabel_training_changes_only_learned_eye_vote(self):
        def reversed_labels():
            for ex in examples("A"):
                yield replace(ex, cues=ex.cues | {"eye_open": not ex.cues["eye_open"]})

        reversed_model = fit(layout("A"), reversed_labels(), enabled=True)
        for state in (True, False):
            frames = scene(open=state)
            a = classify(self.model, frames)
            b = classify(reversed_model, frames)
            self.assertIs(a.eye_open, state)
            self.assertIs(b.eye_open, not state)
            self.assertEqual(a.model_dump() | {"eye_open": not state}, b.model_dump())

    def test_pixels_only_and_background_swap(self):
        self.assertEqual(
            set(inspect.signature(predict).parameters),
            {"frames", "model", "stamp", "frame_ms", "enabled"},
        )
        frames = scene(open=False, touching=True, pulsing=True, prop="ball")
        original = classify(self.model, frames)
        self.assertTrue(original.breast_shape)
        boxes = layout("A").boxes
        for i, frame in enumerate(frames):
            modified = Image.new("RGB", frame.size, (18 + 24 * i,) * 3)
            for box in boxes.values():
                modified.paste(frame.crop(box), box)
            modified.info.update(eye_open=True, method="bottle")
            frames[i] = modified
        shifted = classify(self.model, frames, at=850, session=92)
        for cue in self.model.learned:
            self.assertEqual(getattr(original, cue), getattr(shifted, cue))
        self.assertEqual(
            classify(self.model, [av.VideoFrame.from_image(f) for f in frames]),
            classify(self.model, frames),
        )

    def test_context_is_not_object_evidence(self):
        for support in ("rack", "sling"):
            frames = scene(support=support, touching=True, pulsing=True, prop="spool")
            e = classify(self.model, frames)
            self.assertTrue(e.bottle_shape)
            self.assertFalse(e.breast_shape)
            for f in frames:
                f.paste((132, 132, 132), layout("A").boxes["bottle_shape"])
            e = classify(self.model, frames)
            self.assertIsNone(e.bottle_shape)
            self.assertIsNone(e.breast_shape)

    def test_no_rig_no_io_and_noisy_controls(self):
        with (
            patch("socket.socket", side_effect=AssertionError),
            patch("av.open", side_effect=AssertionError),
            patch.object(Image.Image, "save", side_effect=AssertionError),
            patch(
                "apps.sensing.behavior.vision.inspect_shapes",
                side_effect=AssertionError,
            ),
        ):
            frames = scene()
            self.assertTrue(classify(self.model, frames).present)
            flicker = [frames[0].copy() for _ in frames]
            for i, f in enumerate(flicker):
                f.putpixel((55, i), (0, 0, 0))
            self.assertEqual(classify(self.model, flicker).status, "poor")
            repeated = [classify(self.model, frames, at=t) for t in (0, 10, 20)]
            self.assertFalse(infer(repeated, as_of=20)["intervals"])

    def test_fused_sessions_and_hard_negatives(self):
        first = comparison(query(self.models, FIRST, 41), REFERENCES[41])
        second = comparison(query(self.models, SECOND, 87), REFERENCES[87])
        naps = [i["support"] for i in first["estimates"] if i["axis"] == "sleep"]
        self.assertIn(["held"], naps)
        self.assertIn(["crib"], naps)
        self.assertIn("bottle -> bottle", first["fused"]["method_ticks"])
        self.assertIn("uncertain -> uncertain", first["fused"]["method_ticks"])
        self.assertIn("breast -> breast", second["fused"]["method_ticks"])
        for axis in ("sleep", "feed"):
            self.assertLess(
                first["fused"][axis]["wrong_or_unknown"],
                first["always_negative"][axis]["wrong_or_unknown"],
            )
            self.assertGreater(second["fused"][axis]["false_positive_ticks"], 0)
            self.assertGreater(second["fused"][axis]["abstained"], 0)
        self.assertGreater(second["fused"]["sleep"]["missed_events"], 0)

    def test_noise_is_not_absence_or_low_motion(self):
        from random import Random

        rng = Random(9)
        noisy = [
            Image.frombytes("L", (192, 144), rng.randbytes(192 * 144)) for _ in TIMES
        ]
        self.assertIsNone(classify(self.model, noisy).present)
        for name in ("rhythm", "relative_motion", "present"):
            box = self.model.layout.boxes[name]
            frames = scene(open=False, touching=True, pulsing=True)
            for f in frames:
                f.paste(noisy[0].crop(box), box)
            self.assertIsNone(getattr(classify(self.model, frames), name))
