"""Offline checks using only invented mechanical parts and decoded pixels."""

import unittest

import av
from PIL import Image, ImageDraw, ImageFilter, ImageOps

from apps.sensing.behavior.shapes import render
from apps.sensing.behavior.vision import inspect_shapes, measure_frames


def burst(
    *,
    seed: int = 12,
    view: int = 0,
    support: str = "held",
    eyes: str = "closed",
    moving: bool = False,
    rocking: bool = True,
    object_kind: str = "none",
    touching: bool = False,
    rhythm: bool = False,
    cover: str = "clear",
    present: bool = True,
) -> list[Image.Image]:
    return render(
        seed=seed,
        view=view,
        support=support,
        eyes=eyes,
        moving=moving,
        rocking=rocking,
        object_kind=object_kind,
        touching=touching,
        rhythm=rhythm,
        cover=cover,
        present=present,
    )


class MeasurementTests(unittest.TestCase):
    def test_default_gate_and_missing_data(self) -> None:
        frames = burst()
        self.assertIsNone(measure_frames(frames))
        self.assertIsNone(measure_frames([], enabled=True))
        self.assertIsNone(measure_frames(frames[:1], enabled=True))
        for result in (
            inspect_shapes(frames),
            inspect_shapes([], enabled=True),
            inspect_shapes(frames[:1], enabled=True),
        ):
            self.assertEqual(
                set(result),
                {
                    "present",
                    "eye_open",
                    "relative_motion",
                    "held",
                    "in_crib",
                    "crossing",
                    "contact",
                    "rhythm",
                    "bottle_shape",
                    "breast_shape",
                    "pacifier",
                },
            )
            self.assertTrue(all(value is None for value in result.values()))

    def test_general_measurement_on_pillow_and_pyav(self) -> None:
        blank = Image.new("RGB", (100, 100))
        block = blank.copy()
        ImageDraw.Draw(block).rectangle((0, 0, 49, 99), fill="white")
        for frames in (
            [blank, block],
            [av.VideoFrame.from_image(f) for f in (blank, block)],
        ):
            result = measure_frames(frames, enabled=True)
            assert result is not None
            self.assertAlmostEqual(result.motion, 0.5, places=2)
            self.assertEqual(result.min_contrast, 0.0)
        still = measure_frames([block, block], enabled=True)
        assert still is not None
        self.assertEqual(still.motion, 0.0)
        self.assertGreater(still.min_contrast, 0.9)

    def test_support_and_relative_motion(self) -> None:
        for support in ("held", "crib", "transfer", "unknown"):
            for moving in (True, False):
                for view in (0, 1):
                    frames = burst(support=support, moving=moving, view=view)
                    result = inspect_shapes(frames, enabled=True)
                    raw = measure_frames(frames, enabled=True)
                    assert raw is not None
                    self.assertGreater(raw.motion, 0)
                    self.assertIs(result["relative_motion"], moving)
                    self.assertIs(result["crossing"], support == "transfer")
                    self.assertIs(
                        result["held"],
                        None if support == "unknown" else support == "held",
                    )
                    self.assertIs(
                        result["in_crib"],
                        None if support == "unknown" else support == "crib",
                    )

    def test_no_method_from_proximity_or_rhythm_alone(self) -> None:
        for kind in ("bottle", "breast", "pacifier", "other", "none"):
            for touching in (False, True):
                for rhythm in (False, True):
                    frames = burst(
                        object_kind=kind, touching=touching, rhythm=rhythm, moving=True
                    )
                    result = inspect_shapes(frames, enabled=True)
                    contact = touching and kind != "none"
                    self.assertIs(result["contact"], contact)
                    self.assertIs(result["rhythm"], rhythm)
                    for name in ("bottle", "breast", "pacifier"):
                        key = name if name == "pacifier" else name + "_shape"
                        self.assertIs(
                            result[key],
                            None
                            if contact and kind == "other" and name != "pacifier"
                            else contact and name == kind,
                        )

    def test_occlusion_and_absence(self) -> None:
        for cover in ("clear", "eyes", "mouth", "all"):
            for eyes in ("open", "closed"):
                frames = burst(
                    cover=cover,
                    eyes=eyes,
                    object_kind="bottle",
                    touching=True,
                    rhythm=True,
                )
                result = inspect_shapes(frames, enabled=True)
                if cover == "all":
                    self.assertTrue(all(v is None for v in result.values()))
                    continue
                self.assertIs(result["present"], True)
                self.assertIs(
                    result["eye_open"], None if cover == "eyes" else eyes == "open"
                )
                for key in ("contact", "rhythm", "bottle_shape"):
                    self.assertIs(result[key], None if cover == "mouth" else True)
        empty = inspect_shapes(burst(present=False, support="crib"), enabled=True)
        self.assertIs(empty.pop("present"), False)
        self.assertTrue(all(v is None for v in empty.values()))

    def test_pixels_and_order_override_metadata(self) -> None:
        frames = burst(
            eyes="open", rhythm=True, moving=True, object_kind="breast", touching=True
        )
        still = inspect_shapes([frames[0]] * len(frames), enabled=True)
        self.assertTrue(all(value is None for value in still.values()))
        moving = inspect_shapes(burst(moving=True, rhythm=False), enabled=True)
        self.assertIs(moving["relative_motion"], True)
        self.assertIs(moving["rhythm"], False)
        single_step = [frames[0]] * 4 + [frames[2]] * 5
        self.assertTrue(
            all(v is None for v in inspect_shapes(single_step, enabled=True).values())
        )
        for frame in frames:
            frame.info.update(
                eyes="closed", rhythm=False, touching=False, support="crib"
            )
        result = inspect_shapes(frames, enabled=True)
        for key in ("eye_open", "rhythm", "relative_motion", "breast_shape", "held"):
            self.assertIs(result[key], True)

    def test_conflicting_and_low_contrast_pixels_are_unknown(self) -> None:
        frames = burst(eyes="open", object_kind="bottle", touching=True)
        frames[4] = burst(eyes="closed", object_kind="bottle", touching=False)[4]
        mixed = inspect_shapes(frames, enabled=True)
        for key in ("eye_open", "contact", "bottle_shape"):
            self.assertIsNone(mixed[key])
        self.assertIs(mixed["held"], True)
        frames[4] = Image.new("L", frames[4].size, 128)
        self.assertTrue(
            all(v is None for v in inspect_shapes(frames, enabled=True).values())
        )

    def test_moving_decoy_on_stationary_rig(self) -> None:
        frames = burst(rocking=False)
        raw = measure_frames(frames, enabled=True)
        assert raw is not None
        self.assertGreater(raw.motion, 0)
        result = inspect_shapes(frames, enabled=True)
        for key in ("relative_motion", "rhythm", "crossing", "contact"):
            self.assertIs(result[key], False)

    def test_held_out_photometric_and_spatial_perturbations(self) -> None:
        for seed in (391, 1739, 7003):
            for view in (0, 1):
                frames = burst(
                    seed=seed,
                    view=view,
                    eyes="open",
                    support="crib",
                    moving=True,
                    object_kind="pacifier",
                    touching=True,
                    rhythm=True,
                )
                changed = [
                    ImageOps.expand(
                        f.filter(ImageFilter.GaussianBlur(0.5)), (5, 3, 0, 2), fill=255
                    )
                    .point(lambda p: p * 0.6 + 45)
                    .convert("RGB")
                    for f in frames
                ]
                result = inspect_shapes(changed, enabled=True)
                for key in (
                    "present",
                    "eye_open",
                    "in_crib",
                    "relative_motion",
                    "contact",
                    "rhythm",
                    "pacifier",
                ):
                    self.assertIs(result[key], True)

    def test_remnant_is_not_empty(self):
        frames = burst()
        for frame in frames:
            rows = frame.point(lambda v: 255 if v < 120 else 0).getprojection()[1]
            top = next(i for i in range(15, 80) if rows[i])
            ImageDraw.Draw(frame).rectangle(
                (0, top + 6, frame.width - 1, top + 49), fill=frame.getpixel((0, 0))
            )
        self.assertIsNone(inspect_shapes(frames, enabled=True)["present"])

    def test_partial_stalls_and_whole_burst_replay(self):
        from apps.sensing.behavior.adapter import analyze
        from apps.sensing.behavior.engine import Stamp, infer

        frames = burst()
        stamps = [
            Stamp(t=i * 10, received=i * 10, seq=i, session=0, view="A")
            for i in range(4)
        ]
        stalled = analyze(
            frames[:1] + frames[1:2] * 8, stamps[0], enabled=True, simulation=True
        )
        self.assertEqual(stalled.status, "frozen")
        cadence = tuple(range(0, 900, 100))
        events = [
            analyze(frames, s, enabled=True, simulation=True, frame_ms=cadence)
            for s in stamps
        ]
        self.assertTrue(events[0].present)
        self.assertFalse(infer(events, as_of=30)["intervals"])
        self.assertNotIn("burst_key", events[0].model_dump())
        for times in (None, cadence[:-1], cadence[:-1] + (990,)):
            self.assertIsNone(
                analyze(
                    frames, stamps[0], enabled=True, simulation=True, frame_ms=times
                ).present
            )

    def test_obscured_tools_do_not_identify_method_or_exclude_pacifier(self):
        for kind, width in (("bottle", 30), ("breast", 25), ("pacifier", 18)):
            for view in (0, 1):
                original = burst(
                    object_kind=kind, touching=True, rhythm=True, view=view
                )
                for visible in range(1, width):
                    frames = []
                    for image in original:
                        f = ImageOps.mirror(image) if view else image.copy()
                        mask = f.point(lambda v: 255 if v < 120 else 0)
                        top = next(
                            i for i in range(15, 80) if mask.getprojection()[1][i]
                        )
                        right = mask.crop((0, top, f.width, top + 1)).getbbox()[2]
                        ImageDraw.Draw(f).rectangle(
                            (right + visible, top, f.width - 1, top + 48),
                            fill=f.getpixel((0, 0)),
                        )
                        frames.append(ImageOps.mirror(f) if view else f)
                    result = inspect_shapes(frames, enabled=True)
                    self.assertTrue(result["rhythm"])
                    for key in ("pacifier", "bottle_shape", "breast_shape"):
                        self.assertIsNone(result[key], (kind, visible, view, key))

    def test_frozen_burst_cannot_supply_behavior_without_adapter(self):
        from itertools import product

        from apps.sensing.behavior.engine import Evidence, infer

        for support, eyes, tool, moving, view in product(
            ("held", "crib"),
            ("open", "closed"),
            ("none", "other", "pacifier", "bottle", "breast"),
            (False, True),
            (0, 1),
        ):
            frames = burst(
                support=support,
                eyes=eyes,
                object_kind=tool,
                touching=True,
                moving=moving,
                rhythm=True,
                view=view,
            )
            frozen = [frames[0].copy() for _ in frames]
            for i, frame in enumerate(frozen):
                frame.info["seq"] = i
            cues = inspect_shapes(frozen, enabled=True)
            events = [
                Evidence.model_validate(
                    dict(t=t, received=t, session=0, seq=t, view="A", **cues)
                )
                for t in (0, 10, 20)
            ]
            report = infer(events, as_of=20)
            self.assertTrue(all(v is None for v in cues.values()))
            self.assertFalse(report["intervals"])
            for row in report["rows"]:
                for axis in ("support", "sleep", "feed", "method"):
                    self.assertEqual(row[axis], "unknown")
        decoded = [av.VideoFrame.from_image(f.convert("RGB")) for f in frozen]
        self.assertTrue(
            all(v is None for v in inspect_shapes(decoded, enabled=True).values())
        )

    def test_vertical_crop_cannot_turn_round_shape_into_bottle(self):
        from apps.sensing.behavior.adapter import analyze
        from apps.sensing.behavior.engine import Stamp, infer

        events = []
        for i in range(3):
            for view in (0, 1):
                frames = burst(
                    seed=12 + i,
                    view=view,
                    object_kind="breast",
                    touching=True,
                    rhythm=True,
                    rocking=False,
                )
                for n, image in enumerate(frames):
                    f = ImageOps.mirror(image) if view else image.copy()
                    mask = f.point(lambda v: 255 if v < 120 else 0)
                    top = next(i for i in range(15, 80) if mask.getprojection()[1][i])
                    right = mask.crop((0, top, f.width, top + 1)).getbbox()[2]
                    for y1, y2 in ((top, top + 23), (top + 36, top + 48)):
                        ImageDraw.Draw(f).rectangle(
                            (right, y1, f.width - 1, y2), fill=f.getpixel((0, 0))
                        )
                    frames[n] = ImageOps.mirror(f) if view else f
                stamp = Stamp(
                    t=10 * i, received=10 * i + 9, session=0, seq=i, view="AB"[view]
                )
                event = analyze(
                    frames,
                    stamp,
                    enabled=True,
                    simulation=True,
                    frame_ms=tuple(range(0, 900, 100)),
                )
                self.assertIsNone(event.bottle_shape)
                self.assertIsNone(event.pacifier)
                events.append(event)
        for row in infer(events, as_of=29)["rows"]:
            self.assertEqual((row["feed"], row["method"]), ("unknown", "unknown"))
