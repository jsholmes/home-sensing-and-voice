"""Compare operator-labelled physical runs. Never grants permission to change hardware."""

import argparse
from pathlib import Path

from benchmark import reliability_rows, table, target_rows, unexercised
from voice_trace import Trace, TraceError, load


def compare(stock: Trace, candidate: Trace) -> str:
    traces = (stock, candidate)
    if any(t.run.evidence != "physical" or not t.acoustic for t in traces):
        raise TraceError("both traces require physical evidence and an acoustic clock")
    a, b = stock.run.versions, candidate.run.versions
    if (a.model, a.provider, a.bridge) != (b.model, b.provider, b.bridge):
        raise TraceError("backend versions must match")
    if (a.satellite, a.firmware) == (b.satellite, b.firmware):
        raise TraceError("no endpoint change to compare")
    if [item.turn for item in stock.attempts] != [
        item.turn for item in candidate.attempts
    ]:
        raise TraceError("turn plan mismatch")
    if stock.run.listen_hours != candidate.run.listen_hours:
        raise TraceError("use equal listening hours for both runs")

    lines = [
        "# Endpoint comparison",
        "",
        "**HOLD pending operator review.** Confirm paired conditions and recording labels before interpreting these numbers.",
        "",
        f"Same bridge `{a.bridge}`, provider `{a.provider}` and model `{a.model}`.",
        "",
    ]
    for name, trace in zip(("Stock", "Candidate"), traces, strict=True):
        versions = trace.run.versions
        error = max(
            c.uncertainty_ms for c in trace.run.clocks.values() if c.layer == "acoustic"
        )
        lines.append(
            f"- {name} uses `{versions.satellite}` with firmware `{versions.firmware}`. Largest acoustic timestamp uncertainty {error:g} ms."
        )
    lines.extend(["", unexercised(stock), ""])
    pairs = zip(target_rows(stock), target_rows(candidate), strict=True)
    lines.extend(
        table(
            "Path|Interval|Start|Goal ms|Attempts|Measured|Failed|Unmeasured|Median ms|p95 ms|Within goal",
            (
                [name, *row]
                for pair in pairs
                for name, row in zip(("Stock", "Candidate"), pair, strict=True)
            ),
        )
    )
    lines.extend(
        table(
            "Reliability|Stock|Candidate|Goal",
            (
                [left[0], left[1], right[1], left[2]]
                for left, right in zip(
                    reliability_rows(stock), reliability_rows(candidate), strict=True
                )
            ),
        )
    )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stock", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    try:
        print(compare(load(args.stock), load(args.candidate)))
    except (OSError, UnicodeError):
        parser.error("unable to read a trace")
    except TraceError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
