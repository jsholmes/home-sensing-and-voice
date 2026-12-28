"""Opt-in, in-process learning from reviewed bursts. No media or model I/O."""

import itertools
import operator
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import reduce
from math import dist, sqrt
from statistics import fmean, median
from types import MappingProxyType
from typing import Literal, Never, TypeAlias

import av
from PIL import Image, ImageChops, ImageMath, ImageStat

from .engine import Evidence, Stamp

Frame: TypeAlias = Image.Image | av.VideoFrame
Box: TypeAlias = tuple[int, int, int, int]
Vector: TypeAlias = tuple[float, ...]
Samples: TypeAlias = dict[int, dict[bool, list[Vector]]]
CUES = (
    "present",
    "held",
    "in_crib",
    "crossing",
    "eye_open",
    "relative_motion",
    "contact",
    "rhythm",
    "bottle_shape",
    "breast_shape",
    "pacifier",
)
OBJECTS = ("bottle_shape", "breast_shape", "pacifier")
TEMPORAL = ("rhythm", "relative_motion")
TEMPORAL_SIZE = 6 + 8  # lag profile and adjacent differences


@dataclass(frozen=True, slots=True)
class Layout:
    view: Literal["A", "B"]
    size: tuple[int, int]
    boxes: Mapping[str, Box] = field(repr=False)
    period_ms: int = 100

    def __post_init__(self) -> None:
        if (
            self.view not in ("A", "B")
            or type(self.period_ms) is not int
            or not 25 <= self.period_ms <= 500
            or type(self.size) is not tuple
            or len(self.size) != 2
            or any(type(d) is not int or not 16 <= d <= 4096 for d in self.size)
            or "present" not in self.boxes
            or set(self.boxes) - set(CUES)
        ):
            raise ValueError("invalid calibration layout")
        for box in self.boxes.values():
            if (
                type(box) is not tuple
                or len(box) != 4
                or any(type(v) is not int for v in box)
            ):
                raise ValueError("invalid region")
            x, y, r, b = box
            if not (
                0 <= x < r <= self.size[0]
                and 0 <= y < b <= self.size[1]
                and 16 <= r - x <= 512
                and 16 <= b - y <= 512
            ):
                raise ValueError("region outside bounds")
        for key in OBJECTS:
            if key not in self.boxes:
                continue
            x, y, r, b = self.boxes[key]
            for context in self.boxes.keys() - set(OBJECTS):
                left, top, right, bottom = self.boxes[context]
                if max(x, left) < min(r, right) and max(y, top) < min(b, bottom):
                    raise ValueError("separate object and non-object regions")


@dataclass(frozen=True, slots=True, repr=False)
class Reviewed:
    session: int
    frames: Sequence[Frame]
    frame_ms: tuple[int, ...]
    cues: Mapping[str, bool | None]


@dataclass(frozen=True, slots=True, repr=False)
class _Features:
    by_cue: dict[str, Vector]
    signature: Vector
    key: int
    replay_bits: tuple[tuple[int, int], ...]


def _normalize(values: Sequence[float], floor: float = 8.0) -> Vector:
    mean = fmean(values)
    scale = max(floor, sqrt(fmean((x - mean) ** 2 for x in values)))
    return tuple((x - mean) / scale for x in values)


def _change_bits(grid: Vector, mean: Vector) -> int:
    # Deviation from this burst's mean preserves motion even at fixed pose.
    # A per-frame code can match a reordered or slightly altered replay.
    bits = 0
    for a, b in zip(mean, grid, strict=True):
        bits = (bits << 2) | (1 if b - a > 0.05 else 2 if a - b > 0.05 else 0)
    return bits


def _describe(
    patches: list[Image.Image],
) -> tuple[Vector, Vector, tuple[int, ...]] | None:
    # Per-frame normalized grids suppress gain and illumination changes.
    grids = []
    for patch in patches:
        contrast = ImageStat.Stat(patch).stddev[0]
        # Reject texture dominated by pixel-scale noise before pooling. A
        # static patch of noise would otherwise look like low motion.
        variation = fmean(
            ImageStat.Stat(
                ImageChops.difference(patch, ImageChops.offset(patch, dx, dy))
            ).mean[0]
            for dx, dy in ((1, 0), (0, 1))
        )
        if contrast < 8 or variation > 0.9 * contrast:
            return None
        grids.append(
            _normalize(
                tuple(patch.resize((10, 10), Image.Resampling.LANCZOS).tobytes()),
                contrast,
            )
        )
    # Require actual change within this region after gain normalization.
    # A changing overlay elsewhere cannot establish freshness here.
    if (
        len(set(grids)) < 8
        or median(dist(a, b) / 10 for a, b in itertools.pairwise(grids)) < 0.025
    ):
        return None
    mean = tuple(fmean(col) for col in zip(*grids, strict=True))
    edges = tuple(
        abs(mean[i] - mean[i + offset])
        for i in range(90)
        if i % 10 != 9
        for offset in (1, 10)
    )
    # The lag profile separates cyclic motion from a single change. Keep
    # successive differences too, so a lone disturbance cannot look regular.
    lags = tuple(
        fmean(dist(a, b) / 10 for a, b in zip(grids[:-k], grids[k:], strict=True))
        for k in range(1, 7)
    )
    changes = tuple(dist(a, b) / 10 for a, b in itertools.pairwise(grids))
    return mean + edges, lags + changes, tuple(_change_bits(g, mean) for g in grids)


def _extract(
    layout: Layout,
    frames: Sequence[Frame],
    frame_ms: tuple[int, ...],
    known: Sequence[Vector],
) -> _Features | None:
    if (
        type(frames) not in (list, tuple)
        or len(frames) != 9
        or type(frame_ms) is not tuple
        or any(type(v) is not int for v in frame_ms)
        or frame_ms != tuple(i * layout.period_ms for i in range(9))
    ):
        return None
    crops: dict[Box, list[Image.Image]] = {box: [] for box in layout.boxes.values()}
    times = []
    for frame in frames:
        if (
            not isinstance(frame, (av.VideoFrame, Image.Image))
            or (frame.width, frame.height) != layout.size
        ):
            return None
        if isinstance(frame, av.VideoFrame):
            if frame.pts is not None:
                if frame.time_base is None or frame.time_base <= 0:
                    return None
                times.append(frame.pts * frame.time_base * 1000)
            frame = frame.to_image()
        if frame.mode not in ("L", "RGB"):
            return None
        gray = frame.convert("L")
        for box, parts in crops.items():
            parts.append(gray.crop(box))
    if times and (
        len(times) != len(frames)
        or any(
            abs(t - times[0] - ms) > 1 for t, ms in zip(times, frame_ms, strict=True)
        )
    ):
        return None
    descriptors = {box: _describe(parts) for box, parts in crops.items()}
    features = {}
    for cue, box in layout.boxes.items():
        descriptor = descriptors[box]
        if descriptor:
            spatial, temporal, _ = descriptor
            # Retain a weak appearance check even on motion cues.
            features[cue] = (
                temporal + tuple(0.035 * v for v in spatial)
                if cue in TEMPORAL
                else spatial
            )
    if "present" not in features:
        return None
    # Average before comparing so temporal rotation cannot bypass the
    # session guard. Only normalized descriptors survive extraction.
    averages = [_average(crops[box]) for box in sorted(crops)]
    signature = _signature(averages, 0, 0)
    if known:
        shifts = (0.0, -0.5, 0.5, -1.0, 1.0, -1.5, 1.5, -2.0, 2.0)
        for dx, dy in itertools.product(shifts, repeat=2):
            shifted = signature if dx == dy == 0 else _signature(averages, dx, dy)
            if any(dist(shifted, v) <= 0.065 * sqrt(len(v)) for v in known):
                return None
    # A loop can restart at a different frame. Reject exact reuse even
    # when its ordering changes. Only calibrated pixels contribute.
    frame_keys = [
        hash(tuple(hash(crops[box][i].tobytes()) for box in sorted(crops)))
        for i in range(9)
    ]
    key = hash(tuple(sorted(frame_keys)))
    # Each unique crop has a fixed slot, even when that cue is unusable.
    # The leading bit preserves length. Keep this separate from the
    # order-invariant signature used to reject training-set copies.
    replay_bits = []
    for i, frame_key in enumerate(frame_keys):
        bits = 1
        for box in sorted(descriptors):
            descriptor = descriptors[box]
            bits = (bits << 200) | (descriptor[2][i] if descriptor else 0)
        replay_bits.append((frame_key, bits))
    return _Features(features, signature, key, tuple(replay_bits))


def _average(parts: list[Image.Image]) -> Image.Image:
    keys = "abcdefghi"
    average: Image.Image = ImageMath.lambda_eval(
        lambda m: reduce(operator.add, (m[k] for k in keys)) / 9,
        **dict(zip(keys, parts, strict=True)),
    ).convert("L")
    return average


def _signature(averages: list[Image.Image], dx: float, dy: float) -> Vector:
    # Inset leaves room to align copies without reading outside the ROI.
    return _normalize(
        tuple(
            value
            for f in averages
            for value in f.resize(
                (8, 8),
                box=(3 + dx, 3 + dy, f.width - 3 + dx, f.height - 3 + dy),
                resample=Image.Resampling.BILINEAR,
            ).tobytes()
        )
    )


@dataclass(frozen=True, slots=True, repr=False)
class _Classifier:
    groups: Samples
    radius: float
    ambiguous: list[Vector]
    appearance_radius: float | None

    def predict(self, x: Vector) -> bool | None:
        votes = []
        familiar = 0
        veto = min((dist(x, v) for v in self.ambiguous), default=float("inf"))
        for classes in self.groups.values():
            neg, pos = (
                min(dist(x, v) for v in classes[label]) for label in (False, True)
            )
            if min(neg, pos) <= self.radius and min(neg, pos) < 0.78 * min(
                max(neg, pos), veto
            ):
                votes.append(pos < neg)
                # Similar lag profiles cannot establish visibility. A distant
                # patch can veto agreement but never count toward a majority.
                if (
                    self.appearance_radius is None
                    or _appearance_distance(x, classes) <= self.appearance_radius
                ):
                    familiar += 1
        if familiar > len(self.groups) // 2 and len(set(votes)) == 1:
            return votes[0]
        return None


def _appearance_distance(x: Vector, classes: dict[bool, list[Vector]]) -> float:
    spatial = x[TEMPORAL_SIZE:]
    return min(
        dist(spatial, v[TEMPORAL_SIZE:])
        for vectors in classes.values()
        for v in vectors
    )


def _radius(distances: list[float]) -> float:
    return max(0.01, 1.5 * sorted(distances)[int(0.9 * len(distances))])


def _learn(
    groups: Samples, ambiguous: list[Vector], *, temporal: bool
) -> _Classifier | None:
    # Both labels must recur within each contributing session. Test separability
    # against other sessions, never a random split of neighboring frames.
    balanced = {
        s: classes
        for s, classes in groups.items()
        if all(len(classes[v]) >= 2 for v in (True, False))
    }
    if len(balanced) < 3:
        return None
    radii = []
    appearances = []
    for label in (False, True):
        hits = total = 0
        for s, classes in balanced.items():
            for x in classes[label]:
                same, opposite = (
                    median(
                        min(dist(x, v) for v in other[k])
                        for sid, other in balanced.items()
                        if s != sid
                    )
                    for k in (label, not label)
                )
                total += 1
                if same < 0.78 * opposite:
                    hits += 1
                    radii.append(same)
                    if temporal:
                        appearances.append(
                            median(
                                _appearance_distance(x, other)
                                for sid, other in balanced.items()
                                if s != sid
                            )
                        )
        if hits < 0.7 * total:
            return None
    return _Classifier(
        balanced, _radius(radii), ambiguous, _radius(appearances) if temporal else None
    )


@dataclass(frozen=True, slots=True, repr=False)
class Calibration:
    layout: Layout
    _models: dict[str, _Classifier]
    _sessions: frozenset[int]
    _signatures: tuple[Vector, ...]

    @property
    def learned(self) -> tuple[str, ...]:
        return tuple(sorted(self._models))

    def __reduce__(self) -> Never:
        raise TypeError("in-memory calibration only")


def fit(
    layout: Layout, examples: Iterable[Reviewed], *, enabled: bool = False
) -> Calibration | None:
    """Build one calibration for one fixed view. Never retain the input frames."""
    if enabled is not True:
        return None
    cfg = Layout(
        layout.view, layout.size, MappingProxyType(dict(layout.boxes)), layout.period_ms
    )
    training: dict[str, Samples] = {key: {} for key in cfg.boxes}
    ambiguous: dict[str, list[Vector]] = {key: [] for key in cfg.boxes}
    signatures: list[Vector] = []
    sessions = set()
    for ex in examples:
        if (
            len(signatures) >= 512
            or type(ex) is not Reviewed
            or type(ex.session) is not int
            or ex.session < 0
            or set(ex.cues) - set(cfg.boxes)
            or any(v is not None and type(v) is not bool for v in ex.cues.values())
            or type(ex.cues.get("present")) is not bool
        ):
            raise ValueError("invalid or excessive reviewed examples")
        f = _extract(cfg, ex.frames, ex.frame_ms, signatures)
        if f is None:
            raise ValueError("unusable or duplicate reviewed example")
        signatures.append(f.signature)
        sessions.add(ex.session)
        for cue, value in ex.cues.items():
            if cue != "present" and not ex.cues["present"]:
                continue
            if value is None:
                if cue in f.by_cue:
                    ambiguous[cue].append(f.by_cue[cue])
                continue
            if cue not in f.by_cue:
                raise ValueError("unusable labeled region")
            classes = training[cue].setdefault(ex.session, {True: [], False: []})
            classes[value].append(f.by_cue[cue])
    models = {
        cue: model
        for cue, groups in training.items()
        if (model := _learn(groups, ambiguous[cue], temporal=cue in TEMPORAL))
    }
    if "present" not in models:
        raise ValueError("insufficient independent presence examples")
    return Calibration(cfg, models, frozenset(sessions), tuple(signatures))


def predict(
    model: Calibration | None,
    frames: Sequence[Frame],
    stamp: Stamp,
    *,
    frame_ms: tuple[int, ...],
    enabled: bool = False,
) -> Evidence | None:
    """Unlabeled query only. A rejected query supplies no usable observations."""
    if enabled is not True:
        return None
    if type(stamp) is not Stamp:
        raise TypeError("expected timing metadata only")
    fields = stamp.model_dump()
    if (
        type(model) is not Calibration
        or stamp.view != model.layout.view
        or stamp.session in model._sessions
    ):
        return Evidence(**fields, status="poor")
    f = _extract(model.layout, frames, frame_ms, model._signatures)
    if f is None:
        return Evidence(**fields, status="poor")
    fields["burst_key"] = f.key
    fields["replay_bits"] = f.replay_bits
    fields["present"] = model._models["present"].predict(f.by_cue["present"])
    if fields["present"] is not True:
        return Evidence(**fields)
    for cue in model.learned:
        if cue != "present" and cue in f.by_cue:
            fields[cue] = model._models[cue].predict(f.by_cue[cue])

    return Evidence(**fields)
