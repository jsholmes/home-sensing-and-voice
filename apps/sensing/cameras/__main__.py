"""Serve the camera bench on IPv4 loopback only."""

import argparse
import asyncio
import hmac
import json
import secrets
import signal
import tempfile
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import NoReturn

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
    closing = False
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
                if closing:
                    reply(503)
                elif (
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
                        not bench.paused
                        and view.state == "online"
                        and view.pts_status != "discontinuity"
                        and view.image
                        and view.image_at is not None
                        and (age := time.monotonic() - view.image_at) < FRESH
                    ):
                        reply(
                            200,
                            view.image,
                            "image/jpeg",
                            f"X-Preview-Age-Ms: {round(age * 1000)}\r\n",
                        )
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
            closing = True
            server.close()
            await bench.stop()


async def check(bench: Bench) -> None:
    async with asyncio.timeout(35):
        while not all(v.image for v in bench.views.values()):
            await asyncio.sleep(0.05)
        for action in ("c246d", "all"):
            if not await bench.control(action) or not bench.exercise:
                raise SystemExit("Synthetic inputs unavailable")
            await bench.exercise
            if bench.test["status"] != "passed":
                raise SystemExit("Synthetic recovery failed")
        await asyncio.sleep(1)
        report = bench.snapshot()
        for key, v in bench.views.items():
            expected = 2 if key in {"wide", "tele"} else 1
            if (
                v.state != "online"
                or not v.image
                or v.outages != expected
                or v.reconnects != expected
                or v.snapshot(time.monotonic())["fps"] is None
            ):
                raise SystemExit("Incomplete synthetic recovery")
        print(json.dumps(report, indent=2))


class PrivateParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # argparse normally echoes rejected arguments, including misplaced URLs.
        super().error(
            "Invalid camera arguments or private file. Check --help and configuration permissions."
        )


async def main() -> None:
    parser = PrivateParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--live", type=Path, metavar="PRIVATE_JSON")
    parser.add_argument(
        "--allow-live-video",
        action="store_true",
        help="Requires approval and --live. Cannot combine with --check.",
    )
    parser.add_argument(
        "--check", action="store_true", help="Run a synthetic outage and exit"
    )
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("invalid port")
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
    stopped = asyncio.Event()
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stopped.set)
    async with serve(bench, 0 if args.check else args.port) as (port, token):
        if args.check:
            await check(bench)
            return
        link = f"http://127.0.0.1:{port}/"
        if args.live:
            # A bearer link must never enter stdout, logs or the command line.
            with tempfile.NamedTemporaryFile(
                mode="w",
                dir=args.live.resolve().parent,
                prefix=".camera-session-",
                suffix=".txt",
            ) as access:
                access.write(link + "#" + token + "\n")
                access.flush()
                print(
                    "Private link beside configuration in",
                    Path(access.name).name,
                    flush=True,
                )
                await stopped.wait()
        else:
            print("Synthetic inputs only", link, flush=True)
            await stopped.wait()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except TimeoutError:
        raise SystemExit("Camera check timed out") from None
    except OSError:
        raise SystemExit(
            "Cannot start camera bench. Check local port and file permissions."
        ) from None
    except KeyboardInterrupt:
        pass
