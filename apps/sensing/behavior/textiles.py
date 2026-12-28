"""Generated still life for software tests. No humans, external images or rig code."""

from collections.abc import Iterator
from dataclasses import dataclass
from math import pi, sin
from random import Random
from typing import Literal

from PIL import Image, ImageDraw, ImageFilter, ImageOps

from .calibration import Layout, Reviewed

TIMES = tuple(range(0, 900, 100))
SIZE = (192, 144)
View = Literal["A", "B"]


@dataclass(frozen=True)
class Arrangement:
    support: str = "sling"
    open: bool = True
    moving: bool = False
    touching: bool = False
    pulsing: bool = False
    prop: str = "spool"
    present: bool = True


def layout(view: View) -> Layout:
    # Operator-calibrated regions. These coordinates never enter the learner
    # except for cropping. Refit after any viewpoint or framing change.
    boxes = {
        "present": (16, 16, 64, 62),
        "eye_open": (70, 15, 123, 54),
        "relative_motion": (15, 66, 62, 104),
        "rhythm": (66, 63, 113, 102),
        "contact": (112, 60, 141, 104),
        "held": (21, 107, 124, 141),
        "in_crib": (21, 107, 124, 141),
        "bottle_shape": (141, 52, 188, 109),
        "breast_shape": (141, 52, 188, 109),
        "pacifier": (141, 52, 188, 109),
    }
    if view == "B":
        boxes = {k: (192 - r, y, 192 - x, b) for k, (x, y, r, b) in boxes.items()}
    return Layout(view, SIZE, boxes)


def pictures(
    a: Arrangement,
    *,
    view: View,
    seed: int,
    session: int,
    obscure: str | None = None,
    capture_seed: int | None = None,
    vibration: float = 0.75,
) -> list[Image.Image]:
    """Jitter, weave, lighting, printed pattern and motion vary independently."""
    rng = Random(seed)
    jitter = Random(seed ^ 0x1582 if capture_seed is None else capture_seed)
    backdrop = Random(1009 * session + int(view == "B"))
    cloth = backdrop.randint(145, 193)
    ink = rng.randint(12, 50)
    paper = rng.randint(208, 245)
    base = Image.new("L", SIZE, cloth)
    draw = ImageDraw.Draw(base)
    run = rng.randint(-65, 65)
    for x in range(-80, 275, rng.randint(7, 13)):
        draw.line((x, 0, x + run, 144), fill=cloth - 45, width=2)
    for _ in range(140):
        x, y = backdrop.randrange(192), backdrop.randrange(144)
        draw.ellipse((x, y, x + 2, y + 2), fill=cloth + 23)
    dx, dy = rng.randint(-2, 2), rng.randint(-2, 2)
    width = rng.randint(2, 4)
    phase = rng.random() * 2 * pi
    blur = rng.uniform(0.25, 0.8)
    if capture_seed is not None:
        phase = jitter.random() * 2 * pi
    images = []
    for n in range(9):
        f = base.copy()
        d = ImageDraw.Draw(f)
        # Wandering light and a swaying cord independent of the reviewed cues.
        x = round(18 + 19 * n + 4 * sin(phase))
        d.line((0, 0, x, 11, 191, 4), fill=ink, width=3)
        if a.present:
            # Folded fabric, rosette, zipper and a sliding bead.
            d.rounded_rectangle(
                (10 + dx, 12 + dy, 133 + dx, 108 + dy),
                13,
                fill=paper,
                outline=ink,
                width=2,
            )
            for r in (18, 12, 6):
                d.ellipse(
                    (40 + dx - r, 39 + dy - r, 40 + dx + r, 39 + dy + r),
                    outline=ink,
                    width=width,
                )
            d.line((18 + dx, 53 + dy, 56 + dx, 22 + dy), fill=ink, width=3)
            height = rng.choice((9, 10)) if a.open else 2
            d.ellipse((74 + dx, 34 + dy - height, 118 + dx, 34 + dy + height), fill=ink)
            if a.open:
                d.line((83 + dx, 34 + dy, 108 + dx, 34 + dy), fill=paper, width=3)
            d.line((20, 84 + dy, 58, 84 + dy), fill=ink, width=2)
            x = 38 + dx + (round(12 * sin(phase + n * 0.8)) if a.moving else 0)
            d.ellipse((x - 6, 77 + dy, x + 6, 91 + dy), fill=ink)
            # A pleat flexes repeatedly, independently of the sliding bead.
            length = round(10 + 7 * sin(phase + n * pi / 2)) if a.pulsing else 10
            d.line(
                (
                    70,
                    80 + dy,
                    78,
                    80 + dy - length,
                    87,
                    80 + dy + length,
                    96,
                    80 + dy - length,
                    108,
                    80 + dy,
                ),
                fill=ink,
                width=width,
            )
            d.rectangle((114 + dx, 69 + dy, 124 + dx, 94 + dy), fill=ink)
            d.line(
                (125 + dx if a.touching else 136 + dx, 81 + dy, 156, 81 + dy),
                fill=ink,
                width=6,
            )
        # Independent support textures and a nearby prop remain when empty.
        if a.support == "sling":
            d.arc((14 + dx, 83 + dy, 130 + dx, 136 + dy), 0, 180, fill=ink, width=8)
        elif a.support == "rack":
            for x in range(21, 125, 17):
                d.rectangle((x + dx, 111 + dy, x + dx + 6, 137 + dy), fill=ink)
        if a.prop == "spool":
            d.rectangle((155 + dx, 63 + dy, 175 + dx, 99 + dy), fill=ink)
            for y in (63, 96):
                d.rectangle((149 + dx, y + dy, 181 + dx, y + dy + 5), fill=ink)
        elif a.prop == "ball":
            d.ellipse((145 + dx, 62 + dy, 183 + dx, 100 + dy), fill=ink)
            d.arc((152 + dx, 65 + dy, 176 + dx, 97 + dy), 90, 275, fill=paper, width=4)
        elif a.prop == "ring":
            d.ellipse((147 + dx, 63 + dy, 181 + dx, 99 + dy), outline=ink, width=6)
        else:
            d.polygon(
                ((147 + dx, 101 + dy), (160 + dx, 58 + dy), (183 + dx, 101 + dy)),
                fill=ink,
            )
        f = f.filter(ImageFilter.GaussianBlur(blur))
        # Subpixel vibration independent of labels, including when all props
        # are still. A repeated crop is never an example of low motion.
        f = f.transform(
            SIZE,
            Image.Transform.AFFINE,
            (
                1,
                0,
                jitter.uniform(-vibration, vibration),
                0,
                1,
                jitter.uniform(-vibration, vibration),
            ),
            resample=Image.Resampling.BILINEAR,
            fillcolor=cloth,
        )
        if view == "B":
            f = ImageOps.mirror(f)
        if obscure:
            f.paste(cloth, layout(view).boxes[obscure])
        images.append(f.convert("RGB"))
    return images


def examples(view: View) -> Iterator[Reviewed]:
    for s in (1, 2, 3):
        rng = Random(s * 127 + int(view == "B"))
        # Cross every prop with each support in every session. Vary activity
        # and contact separately. Unresolved methods have no method labels.
        for i in range(36):
            a = Arrangement(
                support=("sling", "rack")[i % 2],
                open=rng.choice((True, False)),
                moving=rng.choice((True, False)),
                touching=rng.choice((True, False)),
                pulsing=rng.choice((True, False)),
                prop=("spool", "ring", "ball", "tassel")[(i // 2) % 4],
                present=i < 28,
            )
            cues = {
                "present": a.present,
                "held": a.support == "sling",
                "in_crib": a.support == "rack",
                "eye_open": a.open,
                "relative_motion": a.moving,
                "contact": a.touching,
                "rhythm": a.pulsing,
                "pacifier": a.prop == "ring",
                "bottle_shape": None if a.prop == "tassel" else a.prop == "spool",
                "breast_shape": None if a.prop == "tassel" else a.prop == "ball",
            }
            yield Reviewed(
                s,
                pictures(a, view=view, seed=rng.randrange(1 << 30), session=s),
                TIMES,
                cues,
            )
