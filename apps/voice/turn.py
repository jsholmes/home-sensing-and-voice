"""One provider turn. The stock bridge never forwards unconfirmed deltas."""

import asyncio
import base64
import json
import time
from collections.abc import AsyncIterable, Callable
from contextlib import suppress
from typing import Literal, Protocol

from websockets.exceptions import WebSocketException

if __package__:
    from .facts import function_outputs
else:
    from facts import function_outputs


Stage = Literal[
    "paired",
    "session_ready",
    "submitted",
    "first_delta",
    "lookup_start",
    "lookup_end",
    "after_lookup_delta",
    "validated",
    "reply_ready",
    "synthesis",
    "first_write",
    "last_write",
    "busy",
    "limited",
    "failed",
]
Result = Literal[
    "answer_written", "cue_written", "input_unclaimed", "reply_unclaimed", "aborted"
]


class StageTimes:
    """One optional, bounded timeline relative to the end of bridge input."""

    def __init__(self, sequence: int) -> None:
        self.sequence = sequence
        self.start = time.monotonic()
        self.path: Literal["local", "buffered", "preconnected"] = "local"
        self.ms: dict[str, float] = {"input_end": 0}
        self.finished = False

    def mark(self, name: Stage) -> None:
        if not self.finished and name not in self.ms:
            self.ms[name] = round((time.monotonic() - self.start) * 1000, 2)

    def finish(self, result: Result) -> None:
        if self.finished:
            return
        self.finished = True
        with suppress(OSError, ValueError):
            print(
                json.dumps(
                    {
                        "type": "bridge_timing",
                        "sequence": self.sequence,
                        "path": self.path,
                        "result": result,
                        "ms": self.ms,
                    }
                ),
                flush=True,
            )


class Wire(Protocol):
    async def send(self, data: str) -> None: ...
    async def recv(self) -> str | bytes: ...


async def send(ws: Wire, kind: str, **data: object) -> None:
    await ws.send(json.dumps(dict(type=kind, **data)))


async def receive(ws: Wire) -> dict:
    event = json.loads(await ws.recv())
    if event["type"] == "error":
        print("API error", event["error"].get("code"), flush=True)
        raise ValueError("provider error")
    return event


async def single(audio: bytes) -> AsyncIterable[bytes]:
    yield audio


async def exchange(
    ws: Wire,
    frames: AsyncIterable[bytes],
    rooms: dict,
    diagnostic: bool = False,
    *,
    preview: Callable[[bytes], None] | None = None,
    timing: StageTimes | None = None,
) -> bytes:
    """Use a fresh, configured socket. Preview is for the synthetic no-tool sink only."""
    if timing:
        timing.mark("session_ready")
    size = 0
    async for frame in frames:
        size += len(frame)
        if not frame or size > 48000 * 20:
            raise ValueError("invalid input frame")
        await send(
            ws, "input_audio_buffer.append", audio=base64.b64encode(frame).decode()
        )
    if not size:
        raise ValueError("empty input")
    await send(ws, "input_audio_buffer.commit")
    await send(ws, "response.create")
    if timing:
        timing.mark("submitted")
    try:
        return await _answer(ws, rooms, diagnostic, preview, timing)
    except asyncio.CancelledError:
        # The owner also closes this single-turn socket, even on a lost cancel.
        with suppress(OSError, WebSocketException):
            async with asyncio.timeout(0.25):
                await send(ws, "response.cancel")
        raise


async def _answer(
    ws: Wire,
    rooms: dict,
    diagnostic: bool,
    preview: Callable[[bytes], None] | None,
    timing: StageTimes | None,
) -> bytes:
    looked_up = False
    pcm = bytearray()
    while True:
        event = await receive(ws)
        if event["type"] == "response.output_audio.delta":
            chunk = base64.b64decode(event["delta"], validate=True)
            if len(pcm) + len(chunk) > 48000 * 60:
                raise ValueError("response too long")
            if chunk and not pcm and timing:
                timing.mark("first_delta")
                if looked_up:
                    timing.mark("after_lookup_delta")
            pcm.extend(chunk)
            if preview is not None and chunk:
                preview(chunk)
        if diagnostic and event["type"] == "response.output_audio_transcript.done":
            print("Synthetic response transcript received")
        if event["type"] != "response.done":
            continue
        response = event["response"]
        if response["status"] != "completed":
            details = response.get("status_details") or {}
            print(
                "response",
                response["status"],
                details.get("reason"),
                (details.get("error") or {}).get("code"),
                flush=True,
            )
            raise ValueError("incomplete response")
        calls = [
            item
            for item in response.get("output", [])
            if item["type"] == "function_call"
        ]
        if calls:
            if looked_up or preview is not None:
                raise ValueError("unexpected tool round")
            if timing:
                timing.mark("lookup_start")
            pcm.clear()
            for item in function_outputs(rooms, calls):
                await send(ws, "conversation.item.create", item=item)
            if timing:
                timing.mark("lookup_end")
            looked_up = True
            await send(ws, "response.create", response={"tool_choice": "none"})
            continue
        if len(pcm) % 2 or not any(pcm):
            raise ValueError("empty or invalid audio")
        if timing:
            timing.mark("validated")
        return bytes(pcm)
