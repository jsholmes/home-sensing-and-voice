"""GET-only demo service for a frozen synthetic clock. Loopback, ephemeral port."""

import argparse
import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from urllib.parse import parse_qs, urlsplit

from apps.sensing.replay import at, context, fixture, replay
from contracts.v1.sensing import Observation, Room


def route(line: bytes, events: list[Observation], now: datetime) -> tuple[int, bytes]:
    parts = line.split()
    if len(parts) != 3 or parts[-1] not in (b"HTTP/1.0", b"HTTP/1.1"):
        return 400, b""
    if parts[0] != b"GET":
        return 405, b""
    url = urlsplit(parts[1].decode("ascii"))
    args = parse_qs(
        url.query, strict_parsing=True, keep_blank_values=True, max_num_fields=2
    )
    if url.scheme or url.netloc or url.fragment:
        return 400, b""
    if url.path == "/v1/sleep/current" and args == {"site": ["demo"]}:
        return 200, replay(events, now).model_dump_json(by_alias=True).encode()
    rooms: tuple[Room, ...] = ("a", "b")
    if url.path == "/v1/status" and not args:
        views = [context(events, r, now).model_dump_json(by_alias=True) for r in rooms]
        return 200, ("[" + ",".join(views) + "]").encode()
    for room in rooms:
        if url.path == "/v1/context" and args == {"site": ["demo"], "room": [room]}:
            return 200, context(events, room, now).model_dump_json(
                by_alias=True
            ).encode()
    return 404, b""


@asynccontextmanager
async def serve(now: datetime) -> AsyncIterator[int]:
    events = fixture()

    async def handle(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            async with asyncio.timeout(1):
                try:
                    header = await reader.readuntil(b"\r\n\r\n")
                    code, body = route(header.split(b"\r\n", 1)[0], events, now)
                except (ValueError, asyncio.LimitOverrunError):
                    code, body = 400, b""
                phrase = {
                    200: "OK",
                    400: "Bad Request",
                    404: "Not Found",
                    405: "Method Not Allowed",
                }[code]
                writer.write(
                    (
                        f"HTTP/1.1 {code} {phrase}\r\nContent-Type: application/json\r\n"
                        f"Cache-Control: no-store\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n"
                    ).encode()
                    + body
                )
                await writer.drain()
        except (TimeoutError, OSError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0, limit=4096)
    async with server:
        yield server.sockets[0].getsockname()[1]


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--at", default="10:35:00", type=at)
    async with serve(parser.parse_args().at) as port:
        print(f"http://127.0.0.1:{port}/v1/status", flush=True)
        await asyncio.Event().wait()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
