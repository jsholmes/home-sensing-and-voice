"""Serve the owner console. Optional owner endpoints manage comments and learning preferences."""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import sqlite3
import subprocess
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

if __package__:
    from .console_data import BAD_DATA, KEY, Console
    from .review_turns import private_json
else:
    from console_data import BAD_DATA, KEY, Console
    from review_turns import private_json

ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/desk.css": ("desk.css", "text/css; charset=utf-8"),
    "/mark.svg": ("mark.svg", "image/svg+xml"),
}
CSP = (
    "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'; "
    "script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self'; "
    "connect-src 'self'; media-src blob:; object-src 'none'"
)
LOCAL = "127.0.0.1"
LSOF = "/usr/sbin/lsof" if Path("/usr/sbin/lsof").is_file() else "/usr/bin/lsof"


def owned_sockets(*filters):
    """Inspect only matching sockets/files for the launch user. No process arguments."""
    try:
        p = subprocess.run(
            [LSOF, "-nP", "-a", "-u", str(os.getuid()), *filters, "-Fpn"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        return p.stdout.splitlines() if p.returncode == 0 else []
    except (OSError, subprocess.SubprocessError):
        return []


def local_user(peer, endpoint):
    if peer[0] != LOCAL or endpoint[0] != LOCAL:
        return False
    names = owned_sockets(f"-iTCP:{peer[1]}", "-sTCP:ESTABLISHED")
    return f"n{LOCAL}:{peer[1]}->{LOCAL}:{endpoint[1]}" in names


def bridge_online(desk):
    host, port = desk.endpoint
    lines = owned_sockets(f"-iTCP:{int(port)}", "-sTCP:LISTEN")
    owners = [s[1:] for s in lines if re.fullmatch("p[0-9]+", s)]
    if len(owners) != 1 or f"n{host}:{port}" not in lines:
        return False
    return "n" + str(desk.release / "bridge.log") in owned_sockets(
        "-p", owners[0], "-d", "1,2"
    )


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 24

    def handle_error(self, request, client_address):
        # Exceptions can contain request paths or private values.
        print("Console connection failed", flush=True)


def unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate key")
    return result


class Handler(BaseHTTPRequestHandler):
    server_version = "Private"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 8

    def log_message(self, *_args):
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Permissions-Policy", "microphone=(),camera=(),geolocation=()")
        self.send_header("Content-Security-Policy", CSP)
        super().end_headers()

    def send_error(self, code, *_args, **_kwargs):
        self.close_connection = True
        self.body(b"Request unavailable", "text/plain", 405 if code == 501 else code)

    def body(self, raw, mime, status=200):
        self.send_response(status)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    def allowed(self):
        gateway = getattr(self.server, "gateway", None)
        if gateway:
            if not gateway.accept(self.headers, self.path):
                return False
            self.path = self.path[len(gateway.prefix) :]
            origin = "https://" + gateway.host
        else:
            host = f"{LOCAL}:{self.server.server_port}"
            if self.headers.get_all("Host") != [host] or any(
                k.lower().startswith(
                    ("tailscale-", "x-forwarded-", "forwarded", "x-real-ip")
                )
                for k in self.headers
            ):
                return False
            origin = "http://" + host
        if self.headers.get_all("Origin", [origin]) != [origin]:
            return False
        if self.headers.get("Sec-Fetch-Site") not in (
            None,
            "same-origin",
            "none",
        ) and not (
            self.path == "/" and self.headers.get("Sec-Fetch-Mode") == "navigate"
        ):
            return False
        if self.path.startswith("/api/") and self.headers.get_all(
            "X-Jarvis-Console"
        ) != ["1"]:
            return False
        if gateway:
            return True
        if not getattr(self, "owner", False):
            self.owner = self.server.verify(
                self.client_address, self.server.server_address
            )
        return self.owner

    def do_POST(self):
        # Consume exactly one bounded body. Never leave a rejected payload in a
        # reused proxy connection. All GET identity checks apply to each POST.
        self.close_connection = True
        if not getattr(self.server.desk, "feedback", None):
            self.send_error(405)
            return
        if (
            not self.allowed()
            or "Origin" not in self.headers
            or self.headers.get_all("Sec-Fetch-Site") != ["same-origin"]
            or self.headers.get_all("Content-Type") != ["application/json"]
            or "Transfer-Encoding" in self.headers
            or "Content-Encoding" in self.headers
        ):
            self.send_error(403)
            return
        match = re.fullmatch(f"/api/turn/({KEY})/comments", self.path)
        lesson = re.fullmatch(r"/api/learning/([a-f0-9]{24})", self.path)
        if not match and not lesson:
            self.send_error(405)
            return
        lengths = self.headers.get_all("Content-Length", [])
        if (
            len(lengths) != 1
            or not re.fullmatch("[1-9][0-9]{0,4}", lengths[0])
            or int(lengths[0]) > 8192
        ):
            self.send_error(413)
            return
        try:
            raw = self.rfile.read(int(lengths[0]))
            if len(raw) != int(lengths[0]):
                raise ValueError("Truncated body")
            change = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_keys)
            result = (
                self.server.desk.manage_lesson(lesson[1], change)
                if lesson
                else self.server.desk.comment(match[1], change)
            )
            self.body(
                json.dumps(result, allow_nan=False).encode(),
                "application/json; charset=utf-8",
            )
        except (ValueError, TypeError, RecursionError):
            self.send_error(400)
        except LookupError:
            self.send_error(404)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True
        except (*BAD_DATA, sqlite3.Error):
            self.send_error(503)

    def do_GET(self):
        if (
            not self.allowed()
            or self.headers.get("Transfer-Encoding")
            or self.headers.get("Content-Length", "0") != "0"
        ):
            self.send_error(403)
            return
        try:
            self.read_request()
        except LookupError:
            self.send_error(404)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True
        except (*BAD_DATA, sqlite3.Error):
            self.send_error(503)

    def read_request(self):
        if self.path in ASSETS:
            name, mime = ASSETS[self.path]
            self.body((Path(__file__).with_name("console") / name).read_bytes(), mime)
            return
        desk = self.server.desk
        if self.path == "/api/index":
            result = desk.index()
            result["access"] = (
                "tailnet" if getattr(self.server, "gateway", None) else "local"
            )
            result["online"] = bridge_online(desk)
            result["asof"] = time.time()
        elif self.path == "/api/learning":
            result = desk.lessons()
        elif self.path == "/api/logs":
            result = desk.logs()
        elif m := re.fullmatch(r"/api/history\?offset=(\d{1,8})", self.path):
            term = unquote(self.headers.get("X-Jarvis-Search", ""))
            if len(term) > 192:
                raise LookupError
            result = desk.history(int(m[1]), term)
        elif m := re.fullmatch(f"/api/turn/({KEY})", self.path):
            result = desk.detail(m[1])
        elif m := re.fullmatch(f"/api/audio/({KEY})/(in|out)", self.path):
            self.body(desk.audio(m[1], m[2]), "audio/wav")
            return
        else:
            raise LookupError
        raw = json.dumps(
            result, allow_nan=False, ensure_ascii=False, separators=(",", ":")
        ).encode()
        self.body(raw, "application/json; charset=utf-8")


def make_server(desk, port, verify=local_user):
    server = Server((LOCAL, port), Handler)
    server.desk = desk
    server.verify = verify
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--port", type=int, default=18734)
    args = parser.parse_args()
    cfg = private_json(args.config)

    def stop(*_):
        raise SystemExit

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGHUP, stop)
    signal.signal(signal.SIGINT, stop)
    with make_server(Console(cfg), args.port) as server:
        print(f"Local console on http://{LOCAL}:{server.server_port}/", flush=True)
        if "tailnet" in cfg:
            if __package__:
                from .tailnet_console import FAILURES, forward
            else:
                from tailnet_console import FAILURES, forward
            try:
                with (
                    make_server(server.desk, 0) as upstream,
                    forward(upstream, cfg["tailnet"]),
                ):
                    server.serve_forever()
                    return
            except FAILURES:
                print("Private route unavailable. Serving locally only.", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
