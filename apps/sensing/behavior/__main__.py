"""Only synthetic inputs. Build a self-contained review file with no server."""

import argparse
import json
from pathlib import Path

from .engine import STEP, infer
from .evaluate import evaluate
from .scenes import DEMO, observe


def dashboard(*, learned: bool = False) -> str:
    """Build one of two fixed synthetic replays. No report or input argument."""
    assets = Path(__file__).parent
    if learned is True:
        from .learned_demo import HOLDOUT, query, train

        events = query(train(), HOLDOUT, 139)
        result = infer(events, as_of=max(e.t for e in events) + STEP - 1)
        title = "Synthetic calibration replay"
        source = "Provisional estimates learned from synthetic textiles."
        guide = (assets / "landmarks.html").read_text(encoding="utf-8")
    else:
        result = infer(
            observe(DEMO, seed=17), as_of=STEP * (sum(s.ticks for s in DEMO) - 1)
        )
        title = "Mechanical replay review"
        source = "Provisional estimates from simulated geometry."
        guide = ""
    html = (assets / "timeline.html").read_text(encoding="utf-8")
    data = json.dumps(result, separators=(",", ":")).replace("<", r"\u003c")
    return (
        html.replace("__TITLE__", title)
        .replace("__SOURCE__", source)
        .replace("__GUIDE__", guide)
        .replace("__DATA__", data)
        .replace("__CSS__", (assets / "timeline.css").read_text(encoding="utf-8"))
        .replace("__JS__", (assets / "timeline.js").read_text(encoding="utf-8"))
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["demo", "learned", "evaluate"])
    mode = parser.parse_args().mode
    if mode != "evaluate":
        output = Path("artifacts") / (
            "calibration.html" if mode == "learned" else "behavior.html"
        )
        output.parent.mkdir(exist_ok=True)
        output.write_text(dashboard(learned=mode == "learned"), encoding="utf-8")
        print("Open", output.resolve().as_uri())
    else:
        print(json.dumps({"synthetic_only": evaluate()}, indent=2))
