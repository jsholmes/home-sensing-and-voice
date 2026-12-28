"""Serve the camera bench on IPv4 loopback only."""

import argparse
import asyncio
import hmac
import json
import secrets
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from .bench import FRESH, Bench, configuration

STATIC = Path(__file__).with_name("static")
FILES = {
    "/": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/style.css": ("style.css", "text/css"),
}


@asynccontextmanager
async def serve(bench: Bench, port: int = 0) -> AsyncIterator[tuple[int, str]]:
    token = secrets.token_urlsafe(32) if bench.urls is not None else "demo"
    assets = {
        path: (mime, (STATIC / name).read_bytes())
        for path, (name, mime) in FILES.items()
    }

    async def handle(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        def reply(
            code: int, content: bytes = b"", mime: str = "text/plain", extra: str = ""
        ) -> None:
            writer.write(
                (
                    f"HTTP/1.1 {code} Response\r\nContent-Type: {mime}\r\nContent-Length: {len(content)}\r\n"
                    "Connection: close\r\nCache-Control: no-store\r\nReferrer-Policy: no-referrer\r\n"
                    "X-Content-Type-Options: nosniff\r\nCross-Origin-Resource-Policy: same-origin\r\n"
                    "Content-Security-Policy: default-src 'self'; img-src 'self' blob:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'\r\n"
                    f"{extra}\r\n"
                ).encode()
                + content
            )

        try:
            async with asyncio.timeout(4):
                header = await reader.readuntil(b"\r\n\r\n")
                request, *lines = header[:-4].decode("ascii").split("\r\n")
                method, path, version = request.split(" ")
                headers = {}
                for line in lines:
                    k, val = line.split(":", 1)
                    if k.lower() in headers or k.strip() != k:
                        reply(403)
                        return
                    headers[k.lower()] = val.strip()
                host = f"127.0.0.1:{writer.get_extra_info('sockname')[1]}"
                if (
                    headers.get("host") != host
                    or headers.get("origin", "http://" + host) != "http://" + host
                    or version != "HTTP/1.1"
                    or "transfer-encoding" in headers
                    or headers.get("content-length", "0") != "0"
                ):
                    reply(403)
                elif method == "GET" and path in assets:
                    mime, body = assets[path]
                    reply(200, body, mime)
                elif not hmac.compare_digest(headers.get("x-bench", ""), token):
                    reply(403)
                elif method == "GET" and path in {"/status", "/report"}:
                    extra = (
                        'Content-Disposition: attachment; filename="camera-report.json"\r\n'
                        if path == "/report"
                        else ""
                    )
                    reply(
                        200,
                        json.dumps(bench.snapshot()).encode(),
                        "application/json",
                        extra,
                    )
                elif (
                    method == "GET"
                    and path.startswith("/frame/")
                    and (view := bench.views.get(path[7:]))
                ):
                    if (
                        view.image
                        and view.last is not None
                        and asyncio.get_running_loop().time() - view.last < FRESH
                    ):
                        reply(200, view.image, "image/jpeg")
                    else:
                        reply(204)
                elif method == "POST" and path.startswith("/control/"):
                    reply(204 if await bench.control(path[9:]) else 409)
                else:
                    reply(404)
                await writer.drain()
        except (OSError, ValueError, EOFError, asyncio.LimitOverrunError):
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", port, limit=8192)
    async with server:
        bench.start()
        try:
            yield server.sockets[0].getsockname()[1], token
        finally:
            server.close()
            await bench.stop()


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--live", type=Path, metavar="PRIVATE_JSON")
    parser.add_argument("--allow-live-video", action="store_true")
    parser.add_argument(
        "--check", action="store_true", help="Run a synthetic outage and exit"
    )
    args = parser.parse_args()
    if bool(args.live) != args.allow_live_video or (args.check and args.live):
        parser.error(
            "Live access needs both --live and --allow-live-video and forbids --check"
        )
    try:
        bench = Bench(configuration(args.live) if args.live else None)
    except (ValueError, OSError, RecursionError):
        parser.error(
            "Invalid private configuration. Check file location, permissions, view IDs and local RTSP endpoints."
        )
    async with serve(bench, 0 if args.check else args.port) as (port, token):
        if args.check:
            async with asyncio.timeout(25):
                while not all(v.state == "online" for v in bench.views.values()):
                    await asyncio.sleep(0.1)
                if not await bench.control("all"):
                    raise RuntimeError("not ready")
                assert bench.exercise
                await bench.exercise
                await asyncio.sleep(1)
                print(json.dumps(bench.snapshot(), indent=2))
                if bench.test["status"] != "passed" or any(
                    v.state != "online" for v in bench.views.values()
                ):
                    sys.exit(1)
            return
        link = f"http://127.0.0.1:{port}/"
        if args.live:
            link += "#" + token
        print(
            "Private live video" if args.live else "Synthetic inputs only",
            link,
            flush=True,
        )
        await asyncio.Event().wait()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
