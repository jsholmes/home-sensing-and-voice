"""Build a self-contained camera replay from an invented bench trace only."""

import base64
import json
import sys
from dataclasses import asdict, dataclass
from io import BytesIO
from pathlib import Path
from typing import TypedDict

from PIL import Image

from . import VIEWS, targets
from .bench import FRESH

LIMIT_MS = int(FRESH * 1000)


@dataclass(frozen=True)
class Frame:
    source: str
    epoch: int
    source_ms: int
    offset_ms: int = 0
    uncertainty_ms: int = 20
    empty: bool = False

    @property
    def acquired_ms(self) -> int:
        return self.source_ms - self.offset_ms

    @property
    def evidence(self) -> str:
        return f"sim:{self.source}:{self.epoch}:{self.source_ms}"


class Sample(TypedDict):
    source: str
    device: str
    role: str
    epoch: int
    state: str
    gap: str
    age_ms: int | None
    acquired_ms: int | None
    uncertainty_ms: int | None
    evidence: str | None
    scene: str
    arrival: dict[str, object] | None


class Step(TypedDict):
    at_ms: int
    title: str
    views: list[Sample]


@dataclass
class Track:
    source: str
    epoch: int = 1
    start_ms: int = 0
    last: Frame | None = None
    gap: str = "Awaiting first frame"

    def restart(self, now: int) -> None:
        self.epoch += 1
        self.start_ms = now
        self.last = None
        self.gap = "Restart · awaiting new epoch"

    def reject_reason(self, now: int, frame: Frame) -> str:
        if frame.source != self.source or frame.epoch != self.epoch:
            return "Wrong source or epoch"
        acquired = frame.acquired_ms
        if acquired < self.start_ms or acquired > now or frame.uncertainty_ms < 0:
            return "Invalid acquisition time"
        if self.last and acquired <= self.last.acquired_ms:
            return "Out of order"
        if now - acquired >= LIMIT_MS:
            return "Arrived expired"
        if now - acquired + frame.uncertainty_ms >= LIMIT_MS:
            return "Clock uncertainty crosses expiry"
        return ""

    def sample(self, now: int, frame: Frame | None = None) -> Sample:
        rejected = self.reject_reason(now, frame) if frame else ""
        if frame and not rejected:
            self.last = frame
            self.gap = ""
        last = self.last
        age = now - last.acquired_ms if last else None
        state = "unknown" if self.gap else "fresh"
        if last and age is not None:
            if age >= LIMIT_MS:
                state = "stale"
                self.gap = self.gap or "No timely frame · cause unknown"
            elif age + last.uncertainty_ms >= LIMIT_MS:
                state = "unknown"
                self.gap = self.gap or "Clock uncertainty crosses expiry"
        scene = "Unknown scene"
        if last and state == "fresh":
            scene = "Empty scene" if last.empty else "Test card"
        arrival = None
        if frame:
            arrival = {
                **asdict(frame),
                "acquired_ms": frame.acquired_ms,
                "evidence": frame.evidence,
                "rejected": rejected,
            }
        device, role = VIEWS[self.source]
        return {
            "source": self.source,
            "device": device,
            "role": role,
            "epoch": self.epoch,
            "state": state,
            "gap": self.gap,
            "age_ms": age,
            "acquired_ms": last.acquired_ms if last else None,
            "uncertainty_ms": last.uncertainty_ms if last else None,
            "evidence": last.evidence if last else None,
            "scene": scene,
            "arrival": arrival,
        }


def replay() -> list[Step]:
    tracks = {key: Track(key) for key in VIEWS}
    steps: list[Step] = []
    for now, title in [
        (100, "All views online"), (500, "Reference restarts"),
        (1100, "New epoch"), (2100, "Empty scene"), (3100, "Reference expires"),
        (3200, "Prior epoch arrives"), (3250, "Out of order"),
        (3300, "Late unique frame"), (4100, "Reference recovers"),
        (5100, "Clock drifts"), (6100, "Timing uncertain"),
        (7100, "Dual-view loss"), (8100, "Shared outage"),
        (9100, "Wide returns"), (10100, "Both lenses back"),
    ]:
        frames: dict[str, Frame | None] = {
            key: Frame(key, track.epoch, now - 100) for key, track in tracks.items()
        }
        if now == 500:
            tracks["e331"].restart(now)
            frames["e331"] = None
        if 2100 <= now < 4100:
            frames["e331"] = {
                3200: Frame("e331", 1, 400),
                3250: Frame("e331", 2, 800),
                3300: Frame("e331", 2, 1200),
            }.get(now)
        if now == 2100:
            frames["c120"] = Frame("c120", 1, 2000, empty=True)
        if now == 5100:
            frames["c120"] = Frame("c120", 1, 5400, offset_ms=400, uncertainty_ms=950)
        if now == 6100:
            frames["c120"] = Frame("c120", 1, 6000, offset_ms=800, uncertainty_ms=1200)
        if now == 7100:
            for key in ("wide", "tele"):
                tracks[key].gap = "Shared device outage · injected"
        if 7100 <= now < 9100:
            frames["wide"] = None
        if 7100 <= now < 10100:
            frames["tele"] = None
        views = [track.sample(now, frames[key]) for key, track in tracks.items()]
        steps.append({"at_ms": now, "title": title, "views": views})
    return steps


def render() -> str:
    cards = {key: targets.target(key) for key in VIEWS}
    steps = replay()
    previews: dict[str, str] = {}
    for step in steps:
        for view in step["views"]:
            ref, acquired = view["evidence"], view["acquired_ms"]
            if view["state"] != "fresh" or ref in previews:
                continue
            if not ref or acquired is None:
                raise ValueError("fresh preview without evidence")
            image = (
                Image.new("RGB", (960, 540), "#a8c8cd")
                if view["scene"] == "Empty scene"
                else targets.animate(cards[view["source"]], acquired / 1000)
            )
            data = BytesIO()
            image.resize((400, 225)).save(data, "JPEG")
            previews[ref] = base64.b64encode(data.getvalue()).decode("ascii")
    template = Path(__file__).with_name("health.html").read_text(encoding="utf-8")
    return template.replace("__TRACE__", json.dumps([steps, previews]).replace("<", r"\u003c"))


if __name__ == "__main__":
    sys.stdout.buffer.write(render().encode("utf-8"))
