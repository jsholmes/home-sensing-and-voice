"""Invented, discrete bursts. Only decoded pixels cross into the cue extractor."""

from dataclasses import dataclass
from random import Random

from .adapter import analyze
from .engine import STEP, Evidence, Stamp
from .shapes import render


@dataclass(frozen=True)
class Scene:
    ticks: int
    support: str = "held"
    eyes: str = "open"
    obj: str = "none"
    touch: bool = False
    rhythm: bool = False
    moving: bool = False
    rocking: bool = False
    present: bool = True
    a: str = "clear"
    b: str = "clear"


DEMO = (
    Scene(4, present=False),
    Scene(5, "crib", obj="bottle"),
    Scene(2, "transfer", moving=True),
    Scene(4, obj="breast", touch=True, rocking=True),
    Scene(5, "held", "open", "breast", True, True, rocking=True, a="mouth"),
    Scene(6, "held", "closed", "breast", True, True, rocking=True, b="eyes"),
    Scene(4, "held", "closed", rocking=True),
    Scene(2, "transfer", "closed"),
    Scene(6, "crib", "closed", a="eyes"),
    Scene(3, "crib", "closed", a="offline", b="offline"),
    Scene(5, "crib", "closed"),
    Scene(4, "crib", obj="pacifier", touch=True, rhythm=True),
    Scene(2, "transfer", moving=True),
    Scene(6, "held", "open", "bottle", True, True, b="all"),
    Scene(3, "held", "open", "bottle", True),
    Scene(5, "unknown", "open", "other", True, True),
    Scene(3, a="all", b="all"),
    Scene(4, rocking=True),
)


def observe(scenes: tuple[Scene, ...], *, seed: int) -> list[Evidence]:
    random = Random(seed)
    events = []
    tick = 0
    sessions = [0, 0]
    for scene in scenes:
        for _ in range(scene.ticks):
            for v, cover in enumerate((scene.a, scene.b)):
                if cover == "offline":
                    sessions[v] += 1
                    continue
                frames = render(
                    seed=random.randrange(1 << 30),
                    view=v,
                    support=scene.support,
                    eyes=scene.eyes,
                    moving=scene.moving,
                    rocking=scene.rocking,
                    object_kind=scene.obj,
                    touching=scene.touch,
                    rhythm=scene.rhythm,
                    cover=cover,
                    present=scene.present,
                )
                stamp = Stamp(
                    view="B" if v else "A",
                    seq=tick,
                    session=sessions[v],
                    t=tick * STEP,
                    received=tick * STEP,
                )
                event = analyze(
                    frames,
                    stamp,
                    enabled=True,
                    simulation=True,
                    frame_ms=tuple(range(0, 900, 100)),
                )
                del frames
                if event is not None:
                    events.append(event)
            tick += 1
    return events
