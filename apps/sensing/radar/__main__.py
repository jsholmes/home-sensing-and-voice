"""Build the synthetic radar explorer as one offline HTML file."""

import argparse
import json
import webbrowser
from pathlib import Path

from .scenes import payload

OUTPUT = Path("artifacts") / "radar-explorer.html"


def page() -> str:
    assets = Path(__file__).parent
    data = json.dumps(payload(), separators=(",", ":"), allow_nan=False)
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
    args = parser.parse_args()
    OUTPUT.parent.mkdir(exist_ok=True)
    OUTPUT.write_text(page(), encoding="utf-8")
    print(f"Synthetic data only. Wrote {OUTPUT}")
    if args.open:
        webbrowser.open(OUTPUT.resolve().as_uri())


if __name__ == "__main__":
    main()
