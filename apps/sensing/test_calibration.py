"""Purely synthetic calibration, counterfactuals and end-to-end checks."""

import inspect
import json
import pickle
import re
import unittest
from dataclasses import replace
from fractions import Fraction
from random import Random
from unittest.mock import patch

import av
from PIL import Image, ImageChops, ImageDraw, ImageEnhance

from apps.sensing.behavior.calibration import Layout, fit, predict
from apps.sensing.behavior.engine import Stamp, infer
from apps.sensing.behavior.learned_demo import (
    FIRST,
    HOLDOUT,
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


def fixed_pose(a, tick):
    """Fixed textile placement, independent sensor variation, no files."""
    frames = pictures(
        a, view="A", session=51, seed=9753, capture_seed=500 + tick, vibration=0.5
    )
    return h264(frames, tick)


def h264(frames, tick, amount=0.025):
    encoder = av.CodecContext.create("libx264", "w")
    encoder.width, encoder.height = layout("A").size
    encoder.pix_fmt = "yuv420p"
    encoder.time_base = Fraction(1, 10)
    encoder.options = {"preset": "ultrafast", "tune": "zerolatency", "crf": "18"}
    decoder = av.CodecContext.create("h264", "r")
    rng = Random(329 + tick)
    result = []
    for i, frame in enumerate(frames):
        noise = Image.frombytes(
            "L", frame.size, rng.randbytes(frame.width * frame.height)
        )
        v = av.VideoFrame.from_image(Image.blend(frame, noise.convert("RGB"), amount))
        v.pts = i
        for packet in encoder.encode(v):
            result.extend(decoder.decode(packet))
    result.extend(decoder.decode(None))
    return result


class CalibrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.models = train()
        cls.model = cls.models["A"]
        cls.reserved = query(cls.models, HOLDOUT, 139)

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

    def test_reject_related_sessions_and_shifted_queries(self):
        first = next(examples("A"))
        frames = first.frames
        for duplicate in (
            [ImageChops.offset(f, 1, -1) for f in frames],
            [ImageChops.offset(f, 2, 2) for f in frames],
            frames[1:] + frames[:1],
            [ImageEnhance.Brightness(f).enhance(0.8) for f in frames],
        ):
            with self.subTest():
                self.assertEqual(classify(self.model, duplicate).status, "poor")
                with self.assertRaisesRegex(ValueError, "duplicate"):
                    fit(
                        layout("A"),
                        [first, replace(first, frames=duplicate, session=7)],
                        enabled=True,
                    )

    def test_separate_appearance_regions(self):
        cfg = layout("A")
        for other in ("present", "contact", "rhythm", "eye_open"):
            with self.assertRaises(ValueError):
                replace(cfg, boxes=cfg.boxes | {"bottle_shape": cfg.boxes[other]})

    def test_av_timing_when_available(self):
        burst = [av.VideoFrame.from_image(f) for f in scene()]
        for i, f in enumerate(burst):
            f.time_base = Fraction(1, 1000)
            f.pts = 1000 + i * 100
        self.assertTrue(classify(self.model, burst).present)
        for invalid in (None, 1300, 1470):
            burst[4].pts = invalid
            self.assertEqual(classify(self.model, burst).status, "poor")

    def test_local_freeze_and_overlay_replays_cannot_confirm_bouts(self):
        frames = scene(open=False, touching=True, pulsing=True, prop="ball")
        self.assertTrue(classify(self.model, frames).rhythm)
        overlay = [frames[0].copy() for _ in frames]
        for i, f in enumerate(overlay):
            ImageDraw.Draw(f).rectangle((i * 16, 0, i * 16 + 15, 10), fill="black")
        for frozen in (
            overlay,
            [
                ImageEnhance.Brightness(frames[0]).enhance(0.9 + i * 0.01)
                for i in range(9)
            ],
        ):
            self.assertEqual(classify(self.model, frozen).status, "poor")
        for location in ((0, 0), (37, 34)):
            events = []
            for t in range(0, 60, 10):
                changed = [f.copy() for f in frames]
                changed[0].putpixel(location, (t,) * 3)
                events.append(classify(self.model, changed, at=t))
            self.assertFalse(infer(events, as_of=59)["intervals"])
        for cue in ("relative_motion", "rhythm"):
            box = layout("A").boxes[cue]
            partial = [f.copy() for f in frames]
            for f in partial:
                f.paste(frames[0].crop(box), box)
            self.assertIsNone(getattr(classify(self.model, partial), cue))

    def test_appearance_gate_cannot_turn_disagreement_into_consensus(self):
        from apps.sensing.behavior.calibration import TEMPORAL_SIZE, _Classifier

        x = (0.0,) * (TEMPORAL_SIZE + 1)
        other = (1.0,) * len(x)
        familiar = {True: [x], False: [other]}
        distant = {True: [other], False: [x[:-1] + (0.5,)]}
        model = _Classifier({1: familiar, 2: familiar, 3: distant}, 1.0, [], 0.2)
        self.assertIsNone(model.predict(x))

    def test_fresh_fixed_pose_windows_are_not_replays(self):
        for active in (False, True):
            with self.subTest(active=active):
                pose = Arrangement(
                    open=False, touching=active, pulsing=active, prop="ball"
                )
                events = [
                    classify(self.model, fixed_pose(pose, i), at=i * 10)
                    for i in range(24)
                ]
                rows = infer(events, as_of=239)["rows"]
                self.assertFalse(any("frozen" in r["views"][0]["cues"] for r in rows))
                self.assertGreaterEqual(sum(r["sleep"] == "asleep" for r in rows), 20)
                self.assertGreaterEqual(
                    sum(r["feed"] == ("active" if active else "none") for r in rows), 20
                )

    def test_subpixel_copies_do_not_create_sessions(self):
        ex = list(examples("A"))
        copied = []
        for session, (dx, dy) in enumerate(
            ((0, 0), (0.5, 0), (0, 0.5), (0.5, 0.5)), start=50
        ):
            for index in (0, 1, 28, 34):
                original = ex[index]
                frames = [
                    f.transform(
                        f.size,
                        Image.Transform.AFFINE,
                        (1, 0, dx, 0, 1, dy),
                        resample=Image.Resampling.BILINEAR,
                    )
                    for f in original.frames
                ]
                self.assertEqual(classify(self.model, frames).status, "poor")
                copied.append(replace(original, session=session, frames=frames))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            fit(layout("A"), copied[:12], enabled=True)

    def test_edited_replays_cannot_confirm(self):
        source = scene(open=False, touching=True, pulsing=True, prop="ball")
        for mode in ("support", "shift", "rotate", "shuffle", "codec", "loop"):
            with self.subTest(mode=mode):
                events = []
                for n in range(6):
                    frames = [f.copy() for f in source]
                    if mode == "shift":
                        frames = [
                            f.transform(
                                f.size,
                                Image.Transform.AFFINE,
                                (1, 0, 0.5 * (n % 2), 0, 1, 0.5 * ((n // 2) % 2)),
                                resample=Image.Resampling.BILINEAR,
                            )
                            for f in frames
                        ]
                    if mode == "support" and n:
                        x = 24 if n % 2 else 55
                        for f in frames:
                            ImageDraw.Draw(f).rectangle(
                                (x, 110, x + 6, 116), fill="white"
                            )
                    if mode in ("rotate", "shuffle", "codec"):
                        frames = frames[n:] + frames[:n]
                        if mode == "shuffle":
                            Random(n).shuffle(frames)
                        frames[0].putpixel((37, 34), (n,) * 3)
                        if mode == "codec":
                            for i, f in enumerate(frames):
                                x = (18 * i + 43 * n) % 148
                                ImageDraw.Draw(f).rectangle(
                                    (x, 0, x + 43, 10), fill="white"
                                )
                            frames = h264(frames, n)
                    if mode == "loop":
                        loop = source + scene()[:2]
                        frames = [loop[(9 * n + i) % 11] for i in range(9)]
                    events.append(classify(self.model, frames, at=n * 10))
                self.assertTrue(events[0].present)
                self.assertFalse(infer(events, as_of=59)["intervals"])

    def test_rotating_the_same_frames_is_not_new_motion(self):
        frames = scene(open=False, touching=True, pulsing=True, prop="ball")
        events = [
            classify(self.model, frames[n:] + frames[:n], at=n * 10) for n in range(6)
        ]
        self.assertFalse(infer(events, as_of=59)["intervals"])

    def test_moving_clock_does_not_refresh_replayed_regions(self):
        original = scene(open=False, touching=True, pulsing=True, prop="ball")
        for source in (original, [original[0]] * 9):
            events = []
            for tick in range(6):
                frames = [f.copy() for f in source]
                for n, f in enumerate(frames):
                    x = (18 * n + 43 * tick) % 148
                    ImageDraw.Draw(f).rectangle((x, 0, x + 43, 10), fill="white")
                events.append(classify(self.model, frames, at=tick * 10))
            self.assertEqual(len({e.burst_key for e in events}), 1)
            report = infer(events, as_of=59)
            self.assertFalse(report["intervals"])
            self.assertTrue(
                all(row["sleep"] == row["feed"] == "unknown" for row in report["rows"])
            )

    def test_unfamiliar_temporal_region_abstains_locally(self):
        for cue, blocked, unaffected in (
            ("relative_motion", "sleep", "feed"),
            ("rhythm", "feed", "sleep"),
        ):
            x, y, right, bottom = self.model.layout.boxes[cue]
            patch = Image.new("RGB", (right - x, bottom - y), "black")
            for i in range(0, patch.width, 10):
                ImageDraw.Draw(patch).rectangle(
                    (i, 0, i + 4, patch.height), fill="white"
                )
            for jitter in (False, True):
                with self.subTest(cue=cue, jitter=jitter):
                    events = []
                    for tick in range(6):
                        frames = pictures(
                            Arrangement(
                                open=False, touching=True, pulsing=True, prop="ball"
                            ),
                            view="A",
                            session=51,
                            seed=9753 + tick,
                        )
                        for n, f in enumerate(frames):
                            offset = (
                                Random(n + 100).uniform(-0.65, 0.65) if jitter else 0
                            )
                            f.paste(
                                patch.transform(
                                    patch.size,
                                    Image.Transform.AFFINE,
                                    (1, 0, offset, 0, 1, 0),
                                    resample=Image.Resampling.BILINEAR,
                                ),
                                (x, y),
                            )
                        event = classify(self.model, frames, at=tick * 10)
                        self.assertIsNone(getattr(event, cue))
                        self.assertTrue(event.present)
                        events.append(event)
                    report = infer(events, as_of=59)
                    self.assertEqual(
                        {e["axis"] for e in report["intervals"]}, {unaffected}
                    )
                    self.assertTrue(
                        all(r[blocked] == "unknown" for r in report["rows"])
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
        for key in ("burst_key", "replay_bits"):
            self.assertIsNotNone(getattr(original, key))
            self.assertNotIn(key, repr(original))
            self.assertNotIn(key, original.model_dump())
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

    def test_learned_html_contains_only_fixed_synthetic_inference(self):
        from apps.sensing.behavior.__main__ import dashboard

        self.assertEqual(set(inspect.signature(dashboard).parameters), {"learned"})
        with (
            patch("socket.socket", side_effect=AssertionError),
            patch("av.open", side_effect=AssertionError),
            patch.object(Image.Image, "save", side_effect=AssertionError),
            patch("apps.sensing.behavior.learned_demo.train", return_value=self.models),
            patch(
                "apps.sensing.behavior.learned_demo.predict", wraps=predict
            ) as classify_burst,
            patch("apps.sensing.behavior.__main__.observe", side_effect=AssertionError),
        ):
            html = dashboard(learned=True)
        self.assertEqual(classify_burst.call_count, 128)
        self.assertIn("Synthetic calibration replay", html)
        self.assertNotIn("simulated geometry", html)
        self.assertNotRegex(
            html.lower(),
            r"https?://|rtsp:|data:image|<img|<video|<audio|localstorage|indexeddb|fetch\(|burst_key|replay_bits|_signatures",
        )
        data = json.loads(
            re.search(
                r'<script id="data" type="application/json">(.*?)</script>', html
            )[1]
        )
        self.assertEqual(data, infer(self.reserved, as_of=639))

    def test_reserved_session_has_both_nap_contexts_and_abstention(self):
        events = self.reserved
        self.assertEqual(len(events), 128)
        trial = comparison(events, REFERENCES[139])
        metrics = trial["fused"]
        self.assertEqual(metrics["sleep"]["matched"], 2)
        self.assertEqual(metrics["sleep"]["missed_events"], 1)
        self.assertGreater(metrics["sleep"]["extra_events"], 0)
        self.assertGreater(metrics["feed"]["abstained"], 0)
        self.assertEqual(metrics["feed"]["matched"], 3)
        self.assertGreater(metrics["method_ticks"]["uncertain -> uncertain"], 0)
        self.assertTrue(
            any(
                r["sleep"] == "asleep" and r["feed"] == "active"
                for r in infer(events, as_of=639)["rows"]
            )
        )
        for axis in ("sleep", "feed"):
            self.assertEqual(trial["abstain"][axis]["wrong_or_unknown"], 64)
            self.assertLess(
                metrics[axis]["wrong_or_unknown"],
                trial["always_negative"][axis]["wrong_or_unknown"],
            )
