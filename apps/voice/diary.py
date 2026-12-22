"""Optional synthetic diary client. No connection at startup and no audio output."""

import asyncio
import math
from collections.abc import Callable
from datetime import UTC, datetime

from contracts.v1.sensing import Diary

PRIVATE = "This needs an authorized private display."
UNAVAILABLE = "The diary is unavailable."
TIMEOUT = 0.2


def describe(snapshot: Diary, now: datetime) -> str:
    if snapshot.as_of > now:
        return UNAVAILABLE
    if snapshot.last_observed is None or snapshot.expires_at is None:
        return "I have no reliable observation."
    if now >= snapshot.expires_at or snapshot.state == "unknown":
        stamp = snapshot.last_observed.astimezone(UTC)
        return f"Current state unknown. Last observation {stamp:%Y-%m-%d %H:%M:%S} UTC."
    if snapshot.state == "awake":
        return "The last observation suggested awake."
    if not snapshot.onset_latest or not snapshot.onset_earliest:
        return UNAVAILABLE
    short = math.floor((snapshot.as_of - snapshot.onset_latest).total_seconds() / 60)
    long = math.ceil((snapshot.as_of - snapshot.onset_earliest).total_seconds() / 60)
    span = (
        f"{short} to {long} minutes"
        if short != long
        else f"{short} minute" + ("s" if short != 1 else "")
    )
    caveat = ", assuming sleep continued during the transfer" if snapshot.gaps else ""
    return f"About {span}{caveat}."


async def fetch(port: int) -> Diary:
    reader, writer = await asyncio.open_connection("127.0.0.1", port, limit=4096)
    try:
        writer.write(
            b"GET /v1/sleep/current?site=demo HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n"
        )
        await writer.drain()
        header = await reader.readuntil(b"\r\n\r\n")
        status, *fields = header.split(b"\r\n")
        if status != b"HTTP/1.1 200 OK":
            raise ValueError("diary unavailable")
        sizes = [
            v.split(b":", 1)[1].strip()
            for v in fields
            if v.lower().startswith(b"content-length:")
        ]
        if len(sizes) != 1 or not sizes[0].isdigit() or not 0 < int(sizes[0]) <= 8192:
            raise ValueError("unexpected response size")
        return Diary.model_validate_json(await reader.readexactly(int(sizes[0])))
    finally:
        writer.close()


async def answer(
    port: int,
    *,
    authorized: bool = False,
    private: bool = False,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> str:
    """The caller must independently authenticate the reader and select a private display."""
    if authorized is not True or private is not True:
        return PRIVATE
    try:
        async with asyncio.timeout(TIMEOUT):
            snapshot = await fetch(port)
            return describe(snapshot, clock())
    except (
        OSError,
        ValueError,
        OverflowError,
        asyncio.IncompleteReadError,
        asyncio.LimitOverrunError,
    ):
        return UNAVAILABLE
