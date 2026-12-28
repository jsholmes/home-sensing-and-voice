"""Local measurements of decoded images. Neither path opens or retains a source."""

import itertools
import re
from collections.abc import Sequence
from dataclasses import dataclass
from math import dist
from statistics import fmean

import av
from PIL import Image, ImageChops, ImageStat

Frame = Image.Image | av.VideoFrame


@dataclass(frozen=True)
class Measurements:
    """Unit-scaled mean absolute luma change and worst frame RMS contrast (2σ)."""

    motion: float
    min_contrast: float
    relative_travel_px: float | None
    stalled: bool


def _luma(frame: Frame) -> Image.Image:
    if isinstance(frame, av.VideoFrame):
        frame = frame.to_image()
    if not isinstance(frame, Image.Image):
        raise TypeError("expected decoded images")
    return frame.convert("L")


@dataclass(frozen=True)
class Regions:
    """Centers of two textured 16 px patches in the first decoded frame."""

    reference: tuple[int, int]
    target: tuple[int, int]


def _shift(
    template: Image.Image, frame: Image.Image, center: tuple[int, int]
) -> tuple[int, int] | None:
    """Integer translation by minimum absolute error. Reject ambiguous matches."""
    x, y = center
    candidates = []
    for dx in range(-6, 7):
        for dy in range(-6, 7):
            patch = frame.crop((x + dx - 8, y + dy - 8, x + dx + 8, y + dy + 8))
            error = ImageStat.Stat(ImageChops.difference(template, patch)).mean[0]
            candidates.append((error, dx, dy))
    candidates.sort()
    error, dx, dy = candidates[0]
    if error > 15 or candidates[1][0] - error < 2 or max(abs(dx), abs(dy)) == 6:
        return None
    return dx, dy


def _travel(frames: Sequence[Frame], regions: Regions) -> float | None:
    """Peak change in relative position. No inference about the objects involved."""
    base = _luma(frames[0])
    if (
        max(abs(a - b) for a, b in zip(regions.reference, regions.target, strict=True))
        < 28
    ):
        return None
    patches = []
    for x, y in (regions.reference, regions.target):
        if not (14 <= x <= base.width - 14 and 14 <= y <= base.height - 14):
            return None
        patch = base.crop((x - 8, y - 8, x + 8, y + 8))
        if ImageStat.Stat(patch).stddev[0] < 12:
            return None
        patches.append(patch)
    peak = 0.0
    for frame in frames[1:]:
        gray = _luma(frame)
        a = _shift(patches[0], gray, regions.reference)
        b = _shift(patches[1], gray, regions.target)
        if a is None or b is None:
            return None
        peak = max(peak, dist(a, b))
    return peak


def measure_frames(
    frames: Sequence[Frame], *, enabled: bool = False, regions: Regions | None = None
) -> Measurements | None:
    """General-purpose changes and contrast only. Values have no behavioral meaning."""
    if enabled is not True or len(frames) < 2:
        return None
    previous = None
    contrast = 1.0
    changes = []
    for frame in frames:
        gray = _luma(frame)
        if not gray.width or not gray.height:
            return None
        if previous is not None:
            if previous.size != gray.size:
                return None
            delta = ImageChops.difference(gray, previous)
            changes.append(ImageStat.Stat(delta).mean[0] / 255)
        contrast = min(contrast, ImageStat.Stat(gray).stddev[0] / 127.5)
        previous = gray
    return Measurements(
        fmean(changes),
        contrast,
        _travel(frames, regions) if regions else None,
        0.0 in changes,
    )


# Below here, the geometry and sampling assumptions apply ONLY to the toy rig.
_KEYS = (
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
)


@dataclass(frozen=True)
class _Sample:
    base: int
    support: str
    offset: int | None = None
    aperture: int | None = None
    jaw: int | None = None
    tool: str | None = None


def _runs(projection: list[int]) -> list[tuple[int, int]]:
    """Contiguous nonempty rows or columns, as half-open intervals."""
    return [match.span() for match in re.finditer(rb"[^\x00]+", bytes(projection))]


def _gap(region: Image.Image) -> int | None:
    leaves = _runs(region.getprojection()[1])
    if len(leaves) != 2 or any(not 2 <= end - start <= 4 for start, end in leaves):
        return None
    return leaves[1][0] - leaves[0][1]


def _contact(strip: Image.Image, left: int, right: int) -> str | None:
    """Locate a silhouette on either side. Only classify a tip adjoining the clamp."""
    sides = []
    for start, end in ((0, left), (right, strip.width)):
        side = strip.crop((start, 0, end, strip.height))
        box = side.getbbox()
        if box:
            x0, _, x1, _ = box
            gap = x0 if start == right else end - x1
            edge = x0 if start == right else x1 - 1
            tip = side.crop((edge, 0, edge + 1, strip.height)).getbbox()
            if gap >= 3:
                continue
            if gap or not tip or not (26 <= tip[1] <= 30 and 29 <= tip[3] <= 33):
                return None
            # Normalize the contacting end to the left for both viewpoints.
            body = side.crop(box)
            sides.append(
                body
                if start == right
                else body.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            )
    if not sides:
        return "none"
    if len(sides) != 1:
        return None
    obj = sides[0]
    # At the rig's fixed scale require a complete body and distal contour.
    # A connector alone is common to every tool. A cut edge can otherwise
    # turn a long cylinder into a dense, roughly square silhouette.
    density = obj.histogram()[255] / (obj.width * obj.height)
    middle = obj.height // 2
    sections = _runs(obj.crop((0, middle, obj.width, middle + 1)).getprojection()[0])
    distal = obj.crop((obj.width - 1, 0, obj.width, obj.height))
    end_fill = distal.histogram()[255] / obj.height
    if (
        len(sections) == 2
        and obj.size == (18, 17)
        and density < 0.55
        and end_fill < 0.4
    ):
        return "pacifier"  # complete loop
    if len(sections) != 1:
        return None
    if obj.size == (30, 13) and density > 0.65 and 0.5 < end_fill < 0.8:
        return "bottle"  # elongated solid with rounded corners
    if obj.size == (25, 21) and density > 0.6 and 0.2 < end_fill < 0.45:
        return "breast"  # rounded body narrowing toward the far edge
    if obj.size == (14, 11) and end_fill > 0.9 and density < 0.6:
        return "other"  # intact wedge, unresolved method
    return None


def _sample(gray: Image.Image) -> _Sample | None:
    if not gray.width or not gray.height:
        return None
    low, high = gray.getextrema()
    if isinstance(high, tuple) or isinstance(low, tuple) or high - low < 40:
        return None
    mask = gray.point(lambda value: 255 if value < (low + high) / 2 else 0)
    # The base is below the sliding frame. Small unrelated parts may pass above it.
    bands = [(a, b) for a, b in _runs(mask.getprojection()[1]) if b - a >= 10]
    if len(bands) not in (1, 2):
        return None
    top, bottom = bands[-1]
    base = mask.crop((0, top, mask.width, bottom))
    box = base.getbbox()
    if not box or not 10 <= base.height <= 20 or not 50 <= box[2] - box[0] <= 80:
        return None
    center = (box[0] + box[2] - 1) // 2
    # Rails have separated uprights. The curved cradle tapers toward the top.
    upper = _runs(base.crop((0, 0, base.width, 3)).getprojection()[0])
    if len(upper) == 2:
        support = "rails"
    elif len(upper) == 1 and upper[0][1] - upper[0][0] < 0.85 * (box[2] - box[0]):
        support = "cradle"
    else:
        support = "unknown"
    if len(bands) == 1:
        # A fragment above the support invalidates an apparently empty view.
        if mask.crop((0, max(0, top - 65), mask.width, top)).getbbox():
            return None
        return _Sample(center, support)

    top, bottom = bands[0]
    if not 46 <= bottom - top <= 52:
        return None
    strip = mask.crop((0, top, mask.width, bottom))
    border = strip.crop((0, 0, strip.width, 3)).getbbox()
    if not border or not 35 <= border[2] - border[0] <= 39:
        return None
    left, _, right, _ = border
    x = (left + right - 1) // 2
    aperture = _gap(strip.crop((x - 13, 4, x + 14, 22)))
    jaw = _gap(strip.crop((x - 10, 24, x + 11, strip.height - 4)))
    tool = _contact(strip, left, right) if jaw is not None else None
    return _Sample(center, support, x - center, aperture, jaw, tool)


def _rhythmic(gaps: Sequence[int]) -> bool | None:
    """Require two regular open-close cycles, not just a moving edge."""
    span = max(gaps) - min(gaps)
    if span <= 1:
        return False
    if span < 4:
        return None
    mid = (max(gaps) + min(gaps)) / 2
    # Ignore intermediate positions. Count alternating excursions at regular intervals.
    peaks = [(i, gap > mid) for i, gap in enumerate(gaps) if abs(gap - mid) >= span / 3]
    return len(peaks) >= 5 and all(
        j - i == 2 and a != b for (i, a), (j, b) in itertools.pairwise(peaks)
    )


def inspect_shapes(
    frames: Sequence[Frame], *, enabled: bool = False
) -> dict[str, bool | None]:
    """Simulation only. Inspect a short ordered burst at the rig's native scale."""
    result: dict[str, bool | None] = dict.fromkeys(_KEYS)
    if enabled is not True or len(frames) < 9:
        return result
    samples = []
    previous = None
    for frame in frames:
        gray = _luma(frame)
        # Also guard direct callers, independently of transport status or metadata.
        # A repeated exposure cannot establish stillness or absence of rhythm.
        if previous is not None and (
            previous.size != gray.size
            or not ImageChops.difference(previous, gray).getbbox()
        ):
            return result
        previous = gray
        sample = _sample(gray)
        if sample is None:
            return result
        samples.append(sample)
    offsets = [s.offset for s in samples if s.offset is not None]
    if not offsets:
        result["present"] = False
        return result
    if len(offsets) != len(samples):
        return result
    result["present"] = True
    travel = max(offsets) - min(offsets)
    if travel <= 1 or travel >= 4:
        result["relative_motion"] = travel >= 4
    bases = [s.base for s in samples]
    crossing = abs(bases[-1] - bases[0]) >= 30
    result["crossing"] = crossing
    supports = {s.support for s in samples}
    if len(supports) == 1 and "unknown" not in supports:
        result["held"] = not crossing and "cradle" in supports
        result["in_crib"] = not crossing and "rails" in supports
    gaps = [s.aperture for s in samples if s.aperture is not None]
    if len(gaps) == len(samples) and (max(gaps) <= 2 or min(gaps) >= 6):
        result["eye_open"] = min(gaps) >= 6
    jaws = [s.jaw for s in samples if s.jaw is not None]
    if len(jaws) == len(samples):
        result["rhythm"] = _rhythmic(jaws)
    tools = {s.tool for s in samples}
    if len(tools) == 1 and None not in tools:
        result["contact"] = "none" not in tools
        if "other" not in tools:
            result["bottle_shape"] = "bottle" in tools
            result["breast_shape"] = "breast" in tools
        result["pacifier"] = "pacifier" in tools
    return result
