"""Only synthetic inputs. Build a self-contained review file with no server."""

import argparse
import json
from pathlib import Path

from .engine import STEP, infer
from .evaluate import evaluate
from .scenes import DEMO, observe


def dashboard() -> str:
    result = infer(
        observe(DEMO, seed=17), as_of=STEP * (sum(s.ticks for s in DEMO) - 1)
    )
    assets = Path(__file__).parent
    html = (assets / "timeline.html").read_text(encoding="utf-8")
    data = json.dumps(result, separators=(",", ":")).replace("<", r"\u003c")
    return (
        html.replace("__DATA__", data)
        .replace("__CSS__", (assets / "timeline.css").read_text(encoding="utf-8"))
        .replace("__JS__", (assets / "timeline.js").read_text(encoding="utf-8"))
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["demo", "evaluate"])
    if parser.parse_args().mode == "demo":
        output = Path("artifacts/behavior.html")
        output.parent.mkdir(exist_ok=True)
        output.write_text(dashboard(), encoding="utf-8")
        print("Open", output.resolve().as_uri())
    else:
        print(json.dumps({"synthetic_only": evaluate()}, indent=2))
