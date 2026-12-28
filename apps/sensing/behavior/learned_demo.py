"""Noninteractive local calibration and independent synthetic query sessions."""

import json
from dataclasses import dataclass
from random import Random

import av
from PIL import Image, ImageDraw

from .calibration import CUES, Calibration, Frame, fit, predict
from .engine import STEP, Evidence, Stamp, infer
from .evaluate import Reference, score
from .textiles import TIMES, Arrangement, View, examples, layout, pictures


@dataclass(frozen=True)
class Segment:
    ticks: int
    scene: Arrangement
    hidden_a: str | None = None
    hidden_b: str | None = None


# No reference spans are given to fit, feature extraction or replay.
FIRST = (
    Segment(4, Arrangement("rack")),
    Segment(4, Arrangement(touching=True, prop="ball")),
    Segment(5, Arrangement(touching=True, pulsing=True, prop="spool"), "contact"),
    Segment(6, Arrangement("sling", False, False, True, True, "spool")),
    Segment(4, Arrangement("sling", False)),
    Segment(3, Arrangement("rack", moving=True)),
    Segment(6, Arrangement("rack", False), None, "eye_open"),
    Segment(4, Arrangement("rack", True, False, True, True, "ring")),
    Segment(5, Arrangement(touching=True, pulsing=True, prop="tassel")),
    Segment(3, Arrangement(present=False)),
)
SECOND = (
    Segment(5, Arrangement("rack", moving=True)),
    Segment(5, Arrangement("rack", False)),
    Segment(3, Arrangement("rack", False), "present", "present"),
    Segment(4, Arrangement("rack", False)),
    Segment(4, Arrangement(moving=True)),
    Segment(6, Arrangement(touching=True, pulsing=True, prop="ball")),
    Segment(3, Arrangement()),
    # Deliberately indistinguishable from sleep and from an uncertain feed.
    Segment(4, Arrangement("sling", False)),
    Segment(4, Arrangement(touching=True, pulsing=True, prop="tassel")),
    Segment(3, Arrangement()),
    Segment(2, Arrangement("sling", False)),
)
# Reserved after development of the classifier on the first two scripts.
HOLDOUT = (
    Segment(3, Arrangement(present=False)),
    Segment(4, Arrangement("rack", open=True)),
    Segment(7, Arrangement("rack", open=False), "eye_open"),
    Segment(4, Arrangement("sling", moving=True)),
    Segment(6, Arrangement("sling", True, False, True, True, "ball"), None, "contact"),
    Segment(4, Arrangement("sling", False, False, True, True, "ball")),
    Segment(4, Arrangement("sling", False, False, False, False, "ring")),
    Segment(4, Arrangement("sling", True, False, True, True, "ring")),
    Segment(6, Arrangement("sling", True, False, True, True, "spool")),
    Segment(4, Arrangement("sling", True, False, False, True, "spool")),
    Segment(5, Arrangement("sling", True, False, True, True, "tassel")),
    Segment(3, Arrangement("rack", open=True)),
    Segment(4, Arrangement("rack", open=False)),  # quiet wake
    Segment(4, Arrangement("rack", open=False), "present", "present"),
    Segment(2, Arrangement("rack", open=False)),
)
REFERENCES = {
    139: Reference(
        ((7, 14), (24, 32), (58, 64)),
        ((18, 28, "breast"), (36, 42, "bottle"), (46, 51, "uncertain")),
    ),
    41: Reference(((13, 23), (26, 32)), ((8, 19, "bottle"), (36, 41, "uncertain"))),
    87: Reference(((5, 17), (41, 43)), ((21, 27, "breast"),)),
}


def train() -> dict[View, Calibration]:
    models: dict[View, Calibration] = {}
    for view in VIEWS:
        model = fit(layout(view), examples(view), enabled=True)
        assert model is not None
        models[view] = model
    return models


VIEWS: tuple[View, ...] = ("A", "B")


def query(
    models: dict[View, Calibration], segments: tuple[Segment, ...], session: int
) -> list[Evidence]:
    random = Random(session)
    events = []
    tick = 0
    for part in segments:
        for _ in range(part.ticks):
            for view in VIEWS:
                images = pictures(
                    part.scene,
                    view=view,
                    session=session,
                    seed=random.randrange(1 << 30),
                    obscure=part.hidden_a if view == "A" else part.hidden_b,
                )
                burst: list[Frame] = [
                    av.VideoFrame.from_image(f) if view == "B" else f for f in images
                ]
                stamp = Stamp(
                    t=tick * STEP,
                    received=tick * STEP + random.randrange(3),
                    view=view,
                    seq=tick,
                    session=session,
                )
                e = predict(models[view], burst, stamp, frame_ms=TIMES, enabled=True)
                assert e is not None
                events.append(e)
            tick += 1
    return events


def controls(model: Calibration) -> dict[str, int]:
    """Whole-frame negative controls. Count any behavioral answer as an error."""
    rng = Random(25)
    source = pictures(Arrangement(open=False), view="A", seed=111, session=91)
    noise = [
        Image.frombytes("L", model.layout.size, rng.randbytes(192 * 144)) for _ in TIMES
    ]
    empty = [Image.new("L", model.layout.size, 128) for _ in TIMES]
    covers = [Image.new("L", model.layout.size, 128) for _ in TIMES]
    overlay = [source[0].copy() for _ in TIMES]
    for i, f in enumerate(covers):
        ImageDraw.Draw(overlay[i]).rectangle((i * 15, 0, i * 15 + 12, 10), fill=20)
        ImageDraw.Draw(f).rectangle((i * 15, 0, i * 15 + 12, 10), fill=20)
    counts = {}
    for name, frames in (
        ("unfamiliar_noise", noise),
        ("blank", empty),
        ("out_of_view", covers),
        ("moving_overlay_on_freeze", overlay),
        ("frozen", [source[0]] * 9),
        ("alternating", [source[i % 2] for i in range(9)]),
    ):
        events = []
        for i in range(4):
            stamp = Stamp(t=STEP * i, received=STEP * i, seq=i, session=91, view="A")
            e = predict(model, frames, stamp, frame_ms=TIMES, enabled=True)
            assert e is not None
            events.append(e)
        counts[name] = sum(
            any(getattr(e, cue) is not None for cue in CUES) for e in events
        )
    return counts


def comparison(events: list[Evidence], ref: Reference) -> dict[str, object]:
    end = max(e.t for e in events) + STEP - 1
    fused = infer(events, as_of=end)
    results = {
        arm: score(infer([e for e in events if e.view == arm], as_of=end), ref)
        for arm in VIEWS
    }
    # An always-negative baseline makes no use of input, including during outages.
    negative = infer([], as_of=end)
    for row in negative["rows"]:
        row["sleep"] = "awake"
        row["feed"] = "none"
    return {
        "fused": score(fused, ref),
        "single_views": results,
        "always_negative": score(negative, ref),
        "abstain": score(infer([], as_of=end), ref),
        "estimates": [
            {
                "axis": x["axis"],
                "start_bin_s": x["start"],
                "end_bin_s": x["end"],
                "confirmed_s": x["confirmed"],
                "support": sorted(
                    {
                        r["support"]
                        for r in fused["rows"]
                        if x["start"] <= r["t"] < x["end"]
                    }
                ),
                "methods": sorted(
                    {
                        r["method"]
                        for r in fused["rows"]
                        if x["axis"] == "feed" and x["start"] <= r["t"] < x["end"]
                    }
                ),
            }
            for x in fused["intervals"]
        ],
    }


def evaluate() -> dict[str, object]:
    models = train()
    return {
        "scope": "Synthetic textile calibration only. No real-world validation.",
        "training_sessions": [1, 2, 3],
        "learned": {v: m.learned for v, m in models.items()},
        "controls_with_any_cue_out_of_four": controls(models["A"]),
        "held_out_session_139": comparison(
            query(models, HOLDOUT, 139), REFERENCES[139]
        ),
        "development_sessions": {
            str(s): comparison(query(models, segments, s), REFERENCES[s])
            for s, segments in ((41, FIRST), (87, SECOND))
        },
    }


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2))
