"""Bounded decoded input. No paths, addresses, stream handles or frame output."""

from collections.abc import Sequence

import av

from .engine import Evidence, Stamp
from .vision import Frame, Regions, inspect_shapes, measure_frames


def analyze(
    frames: Sequence[Frame],
    stamp: Stamp,
    *,
    enabled: bool = False,
    simulation: bool = False,
    frame_ms: tuple[int, ...] | None = None,
    regions: Regions | None = None,
) -> Evidence | None:
    """Stamp one burst. The ordinary adapter supplies zero semantic cues."""
    if enabled is not True:
        return None
    if type(stamp) is not Stamp:
        raise TypeError("expected timing metadata only")
    fields = stamp.model_dump()
    if not 2 <= len(frames) <= 32 or any(
        f.width * f.height > 4096 * 2160 for f in frames
    ):
        return Evidence(**fields, status="poor")
    measurements = measure_frames(frames, enabled=True, regions=regions)
    if measurements is None:
        return Evidence(**fields, status="poor")
    if measurements.stalled:
        return Evidence(**fields, status="frozen")
    if measurements.min_contrast < 0.05:
        return Evidence(**fields, status="poor")
    if simulation is True:
        # These relative sample times are used only as a cadence gate.
        if len(frames) != 9 or frame_ms != tuple(range(0, 900, 100)):
            return Evidence(**fields, status="poor")
        # Process-local comparison only. Never serialize these or the pixels.
        fields["burst_key"] = hash(
            tuple(
                hash(
                    f.to_image().convert("L").tobytes()
                    if isinstance(f, av.VideoFrame)
                    else f.convert("L").tobytes()
                )
                for f in frames
            )
        )
        fields.update(inspect_shapes(frames, enabled=True))
    return Evidence(
        **fields,
        motion=measurements.motion,
        relative_travel_px=measurements.relative_travel_px,
        min_contrast=measurements.min_contrast,
    )
