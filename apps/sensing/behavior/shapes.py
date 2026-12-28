"""Simulation only. A sliding carriage with shutters, a clamp and interchangeable tools.

The diary vocabulary names analogues on a mechanical test rig. No people, image
assets, annotations, or scene parameters accompany the returned pixels.
"""

from math import pi, sin
from random import Random

from PIL import Image, ImageDraw, ImageOps


def _tool(draw: ImageDraw.ImageDraw, kind: str, x: int, y: int, ink: int) -> None:
    if kind == "none":
        return
    draw.rectangle((x, y - 1, x + 8, y + 1), fill=ink)
    if kind == "bottle":
        draw.rounded_rectangle((x + 6, y - 6, x + 29, y + 6), 3, fill=ink)
    elif kind == "breast":
        draw.ellipse((x + 4, y - 10, x + 24, y + 10), fill=ink)
    elif kind == "pacifier":
        draw.rectangle((x + 4, y - 8, x + 6, y + 8), fill=ink)
        draw.ellipse((x + 6, y - 5, x + 17, y + 5), outline=ink, width=3)
    else:
        draw.polygon(((x + 4, y), (x + 13, y - 5), (x + 13, y + 5)), fill=ink)


def render(
    *,
    seed: int,
    view: int,
    support: str,
    eyes: str,
    moving: bool,
    rocking: bool,
    object_kind: str,
    touching: bool,
    rhythm: bool,
    cover: str,
    present: bool = True,
) -> list[Image.Image]:
    """Return nine equally spaced samples. The second view reverses the travel axis."""
    if (
        view not in (0, 1)
        or support not in ("held", "crib", "transfer", "unknown")
        or eyes not in ("open", "closed")
        or cover not in ("clear", "eyes", "mouth", "all")
        or object_kind not in ("bottle", "breast", "pacifier", "other", "none")
    ):
        raise ValueError("unsupported test rig configuration")
    rng = Random(seed * 2 + view)
    origin = rng.randint(72, 80)
    y = rng.randint(21, 26)
    ink, paper = rng.randint(10, 75), rng.randint(185, 250)
    clearance = rng.randint(6, 10)
    amplitude = rng.randint(3, 5)
    phase = rng.uniform(0, 2 * pi)
    gap = rng.randint(7, 9) if eyes == "open" else rng.randint(1, 2)
    frames = []
    for i in range(9):
        frame = Image.new("L", (180, 112), paper)
        draw = ImageDraw.Draw(frame)
        # An unrelated part travels even on an empty or stationary rig.
        dx = 8 + i * 17
        draw.ellipse((dx, 4, dx + 13, 12), fill=ink)
        base = origin
        if rocking:
            base += round(5 * sin(i * pi / 4 + phase))
        if support == "transfer":
            base += (i - 4) * 5

        if support == "crib":
            draw.line(
                (
                    (base - 36, y + 57),
                    (base - 36, y + 71),
                    (base + 36, y + 71),
                    (base + 36, y + 57),
                ),
                fill=ink,
                width=5,
            )
        elif support == "unknown":
            draw.rectangle((base - 31, y + 60, base + 31, y + 70), fill=ink)
        else:
            draw.ellipse((base - 27, y + 57, base + 27, y + 73), fill=ink)

        if present:
            x = base + (round(amplitude * sin(i * pi / 3 + phase)) if moving else 0)
            draw.rectangle((x - 18, y, x + 18, y + 48), outline=ink, width=3)
            # Two shutter leaves, then a fixed and a sliding jaw.
            draw.rectangle((x - 12, y + 5, x + 12, y + 7), fill=ink)
            draw.rectangle((x - 12, y + 8 + gap, x + 12, y + 10 + gap), fill=ink)
            stroke = round(3 - 3 * sin((i + 1) * pi / 2)) if rhythm else 0
            draw.rectangle((x - 8, y + 28, x + 18, y + 30), fill=ink)
            draw.rectangle((x - 8, y + 34 + stroke, x + 8, y + 36 + stroke), fill=ink)
            tip = x + 19 + (0 if touching else clearance)
            _tool(draw, object_kind, tip, y + 29, ink)
            if cover == "eyes":
                draw.rectangle((x - 16, y + 3, x + 16, y + 22), fill=ink)
            if cover == "mouth":
                draw.rectangle((x - 16, y + 24, x + 23, y + 44), fill=ink)
        if cover == "all":
            draw.rectangle((0, 15, frame.width - 1, frame.height - 1), fill=ink)
        frames.append(ImageOps.mirror(frame) if view else frame)
    return frames
