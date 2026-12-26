"""Optional owner-only Tailscale Serve route. Never enable Funnel or change ACLs."""

from __future__ import annotations

import hmac
import ipaddress
import json
import re
import secrets
import signal
import subprocess
import threading
import time
from contextlib import contextmanager
from pathlib import Path

# The macOS shell shim can exit before its Serve child. Own the CLI directly.
APP = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
CLI = next(
    (name for name in (APP, "/usr/local/bin/tailscale") if Path(name).is_file()),
    "/usr/bin/tailscale",
)
PORT = 9443
FAILURES = (
    OSError,
    ValueError,
    KeyError,
    TypeError,
    AttributeError,
    subprocess.SubprocessError,
)


def status(*args):
    output = subprocess.run(
        [CLI, *args, "status", "--json"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=True,
        timeout=6,
    )
    return json.loads(output.stdout)


class Gateway:
    def __init__(self, cfg):
        self.hostname = cfg["host"]
        self.owner = cfg["owner"]
        if (
            not self.owner
            or not self.owner.isascii()
            or not re.fullmatch(r"[a-z0-9-]+\.[a-z0-9-]+\.ts\.net", self.hostname)
        ):
            raise ValueError("Invalid private route")
        self.host = f"{self.hostname}:{PORT}"
        self.prefix = "/" + secrets.token_urlsafe(32)
        self.lock = threading.Lock()
        self.until = 0
        self.peers = set()
        self.process = None
        self.target = None

    def addresses(self, state):
        me = state["Self"]
        uid = me["UserID"]
        if (
            not uid
            or state["BackendState"] != "Running"
            or me.get("Tags")
            or me["DNSName"].rstrip(".") != self.hostname
            or state["User"][str(uid)]["LoginName"] != self.owner
        ):
            return set()
        return {
            str(ipaddress.ip_address(raw))
            for dev in [me, *state.get("Peer", {}).values()]
            if dev.get("UserID") == uid
            and not dev.get("Tags")
            and not dev.get("Expired")
            for raw in dev.get("TailscaleIPs", [])
        }

    def route(self, state):
        def exact(config):
            return (
                not config.get("AllowFunnel", {}).get(self.host)
                and config.get("TCP", {}).get(str(PORT), {}).get("HTTPS") is True
                and config.get("Web", {}).get(self.host, {}).get("Handlers")
                == {"/": {"Proxy": self.target}}
            )

        return not state.get("AllowFunnel", {}).get(self.host) and any(
            exact(v) for v in state.get("Foreground", {}).values()
        )

    def trusted(self, peer):
        if not self.process or self.process.poll() is not None:
            return False
        try:
            peer = str(ipaddress.ip_address(peer))
            with self.lock:
                if time.monotonic() >= self.until:
                    self.peers.clear()
                    if not self.route(status("serve")):
                        return False
                    self.peers = self.addresses(status())
                    self.until = time.monotonic() + 45
                return peer in self.peers
        except FAILURES:
            return False

    def matches_host(self, headers):
        return headers.get_all("Host") == [self.host]

    def accept(self, headers, path):
        # Never trust request headers on the direct Mac port. Serve reuses
        # upstream sockets, even for different users. Validate each new request.
        logins = headers.get_all("Tailscale-User-Login", [])
        sources = headers.get_all("X-Forwarded-For", [])
        return (
            self.matches_host(headers)
            and headers.get_all("X-Forwarded-Proto") == ["https"]
            and len(logins) == 1
            and logins[0].isascii()
            and hmac.compare_digest(logins[0], self.owner)
            and len(sources) == 1
            and path.isascii()
            and hmac.compare_digest(path[: len(self.prefix) + 1], self.prefix + "/")
            and self.trusted(sources[0])
        )

    def start(self, port):
        available = self.addresses(status())
        current = status("serve")
        if not available or any(
            str(PORT) in cfg.get("TCP", {})
            or self.host in cfg.get("Web", {})
            or cfg.get("AllowFunnel", {}).get(self.host)
            for cfg in [current, *current.get("Foreground", {}).values()]
        ):
            raise ValueError("Private route unavailable or occupied")
        # Bind the random loopback port first. The upstream-only prefix is a
        # per-process route guard, never the owner credential or a browser URL.
        self.target = f"http://127.0.0.1:{port}{self.prefix}"
        self.process = subprocess.Popen(
            [CLI, "serve", f"--https={PORT}", self.target],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(18):
            if self.process.poll() is not None:
                break
            if self.route(status("serve")):
                self.peers = available
                self.until = time.monotonic() + 45
                return
            time.sleep(0.14)
        raise ValueError("Private route not verified")

    def close(self):
        proc = self.process
        self.process = None
        if not proc or proc.poll() is not None:
            return
        proc.send_signal(signal.SIGINT)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.terminate()
            proc.wait(timeout=4)
        for _ in range(12):
            if not self.route(status("serve")):
                return
            time.sleep(0.15)
        print("Private route teardown unconfirmed", flush=True)


@contextmanager
def forward(server, config):
    proxy = Gateway(config)
    server.gateway = proxy
    try:
        proxy.start(server.server_port)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            print("Private HTTPS route verified", flush=True)
            yield
        finally:
            server.shutdown()
    finally:
        proxy.close()
