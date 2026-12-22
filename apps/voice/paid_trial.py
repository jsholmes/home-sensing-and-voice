"""Optional one-case native trial. Never imported or invoked by the live bridge."""

import argparse
import asyncio
import datetime as dt
import json
import os
import sqlite3
import time
import wave
from contextlib import closing
from pathlib import Path

from comparison import CASES, readings
from realtime import MODEL, session
from turn import StageTimes, Wire, exchange, single

# Explicitly reviewed model ceilings and maximum modality rates in micro-USD per token.
# Count a completely full input context and full output allowance independently.
PRICED_MODEL = "gpt-realtime-2.1"
MAX_RESPONSES = 2
RESERVE_CENTS = (MAX_RESPONSES * (128000 * 32 + 32000 * 64) + 9999) // 10000


def reserve(
    db: sqlite3.Connection, case: str, budget_cents: int, *, approved: bool
) -> int:
    """Permanently reserve before network I/O, including failures, across restarts."""
    if approved is not True or type(budget_cents) is not int or budget_cents <= 0:
        raise ValueError("explicit positive budget and approval required")
    if (
        MODEL != PRICED_MODEL
        or case not in CASES
        or CASES[case].target == "interruption"
    ):
        raise ValueError("unsupported model or case")
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "CREATE TABLE IF NOT EXISTS reservations (id INTEGER PRIMARY KEY, budget INTEGER, cents INTEGER, scenario TEXT)"
        )
        maximum, used = db.execute(
            "SELECT min(budget), coalesce(sum(cents),0) FROM reservations"
        ).fetchone()
        if maximum is not None and maximum != budget_cents:
            raise ValueError("budget differs from existing trial")
        if used + RESERVE_CENTS > budget_cents:
            raise ValueError("insufficient unreserved budget")
        return db.execute(
            "INSERT INTO reservations(budget,cents,scenario) VALUES (?,?,?)",
            (budget_cents, RESERVE_CENTS, case),
        ).lastrowid


class Meter:
    def __init__(self, ws: Wire):
        self.ws = ws
        self.requests = 0
        self.usage: list[tuple[int, int] | None] = []

    async def send(self, data: str) -> None:
        if json.loads(data)["type"] == "response.create":
            if self.requests >= MAX_RESPONSES:
                raise ValueError("response budget exceeded")
            self.requests += 1
        await self.ws.send(data)

    async def recv(self) -> str | bytes:
        data = await self.ws.recv()
        event = json.loads(data)
        if event["type"] == "response.done":
            usage = event["response"].get("usage") or {}
            a, b = usage.get("input_tokens"), usage.get("output_tokens")
            self.usage.append(
                (a, b) if type(a) is int and type(b) is int and min(a, b) >= 0 else None
            )
        return data

    def estimate(self) -> int | None:
        if not self.requests or self.requests != len(self.usage) or None in self.usage:
            return None
        return sum(
            pair[0] * 32 + pair[1] * 64 for pair in self.usage if pair is not None
        )


def read_question(path: Path) -> bytes:
    with wave.open(str(path), "rb") as source:
        if (source.getframerate(), source.getsampwidth(), source.getnchannels()) != (
            24000,
            2,
            1,
        ):
            raise ValueError("expected 24 kHz mono 16-bit synthetic WAV")
        data = source.readframes(240001)
        if not 4800 <= len(data) <= 480000 or len(data) != source.getnframes() * 2:
            raise ValueError("expected 0.1 to 10 seconds of complete audio")
        return data


async def run(
    root: Path, case: str, question: bytes, budget: int, *, approved: bool
) -> dict:
    if not approved or not os.environ.get("OPENAI_API_KEY"):
        raise ValueError("missing approval or dedicated environment key")
    if not 4800 <= len(question) <= 480000 or len(question) % 2:
        raise ValueError("invalid synthetic question")
    root.mkdir(mode=0o700, exist_ok=True)
    if root.stat().st_mode & 0o077:
        raise ValueError("use a private trial directory")
    with closing(sqlite3.connect(root / "budget.sqlite")) as db:
        attempt = reserve(db, case, budget, approved=approved)
    timing = StageTimes(attempt)
    async with asyncio.timeout(18), session(os.environ["OPENAI_API_KEY"]) as ws:
        meter = Meter(ws)
        answer = await exchange(
            meter, single(question), readings(time.time()), timing=timing
        )
        elapsed = round((time.monotonic() - timing.start) * 1000, 2)
    path = root / f"{attempt:05d}-{case}.wav"
    with path.open("xb") as buffer, wave.open(buffer, "wb") as output:
        output.setparams((1, 2, 24000, 0, "NONE", "NONE"))
        output.writeframes(answer)
    return {
        "case": case,
        "attempt": attempt,
        "model": MODEL,
        "reserved_cents": RESERVE_CENTS,
        "estimated_upper_micro_usd": meter.estimate(),
        "response_complete_ms": elapsed,
        "server_ms": timing.ms,
        "requests": meter.requests,
        "answer": path.name,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-paid-synthetic", action="store_true", required=True)
    parser.add_argument(
        "--rates-reviewed-utc",
        required=True,
        help="Today's UTC date after checking model ceilings and prices",
    )
    parser.add_argument("--budget-cents", type=int, required=True)
    parser.add_argument(
        "--case",
        choices=[n for n, c in CASES.items() if c.target != "interruption"],
        required=True,
    )
    parser.add_argument("--synthetic-wav", type=Path, required=True)
    parser.add_argument("--private-trial", type=Path, required=True)
    args = parser.parse_args()
    if args.rates_reviewed_utc != dt.datetime.now(dt.UTC).date().isoformat():
        parser.error("review current rates before this run")
    if args.private_trial.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
        parser.error("keep trial data outside this repository")
    question = read_question(args.synthetic_wav)
    print(
        json.dumps(
            asyncio.run(
                run(
                    args.private_trial,
                    args.case,
                    question,
                    args.budget_cents,
                    approved=args.allow_paid_synthetic,
                )
            )
        )
    )


if __name__ == "__main__":
    main()
