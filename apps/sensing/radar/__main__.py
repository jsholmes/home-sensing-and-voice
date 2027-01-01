"""Build the synthetic radar explorer as one offline HTML file."""

import argparse
import json
import webbrowser
from collections.abc import Sequence
from pathlib import Path

from .ods_fixture import ODS_SCENES
from .scenes import SCENES, Scene, payload

OUTPUT = Path("artifacts") / "radar-explorer.html"
ODS_OUTPUT = Path("artifacts") / "radar-ods.html"


def page(scenes: Sequence[Scene] = SCENES) -> str:
    assets = Path(__file__).parent
    data = json.dumps(payload(scenes), separators=(",", ":"), allow_nan=False)
    html = (assets / "explorer.html").read_text(encoding="utf-8")
    for mark, text in (
        ("__CSS__", (assets / "explorer.css").read_text(encoding="utf-8")),
        ("__JS__", (assets / "explorer.js").read_text(encoding="utf-8")),
        ("__DATA__", data.replace("<", r"\u003c")),
    ):
        html = html.replace(mark, text)
    return html


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--open", action="store_true", help="open it in a browser")
    parser.add_argument("--ods", action="store_true", help="show decoded ODS packets")
    args = parser.parse_args()
    output, scenes = (ODS_OUTPUT, ODS_SCENES) if args.ods else (OUTPUT, SCENES)
    output.parent.mkdir(exist_ok=True)
    output.write_text(page(scenes), encoding="utf-8")
    print(f"Synthetic data only. Wrote {output}")
    if args.open:
        webbrowser.open(output.resolve().as_uri())


if __name__ == "__main__":
    main()
