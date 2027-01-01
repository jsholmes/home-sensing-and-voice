"""Multiple C5s, one TLS ingestion endpoint and one private read-only display."""

import hmac
import http.server
import ipaddress
import json
import os
import re
import ssl
import threading
import time
from collections import deque
from pathlib import Path

if __package__:
    from .score import Detector, decode
else:
    from score import Detector, decode


class Stream:
    def __init__(self):
        self.lock = threading.Lock()
        self.history = deque(maxlen=300)
        self.detector = Detector()
        self.boot = None
        self.seq = 0
        self.version = 0
        self.slot = None
        self.pending = False
        self.report = None
        self.last = None
        self.drops = 0

    def ingest(self, body, now):
        lines = body.splitlines()
        if not 1 <= len(lines) <= 13 or not re.fullmatch(
            rb"[1-9][0-9]{0,8} [0-9]{1,10} [0-9]{1,10} ota_[01] [01]", lines[0]
        ):
            raise ValueError
        version, boot, seq, slot, pending = lines[0].split()
        seq = int(seq)
        rows = []
        for line in lines[1:]:
            if not re.fullmatch(rb"CSI [0-9]{1,10} -?[0-9]{1,3} [0-9a-f]{212}", line):
                raise ValueError
            row = decode(line)
            if not 0 <= row[0] < 2**32 or not -128 <= row[1] <= 0:
                raise ValueError
            rows.append(row)
        with self.lock:
            if self.boot == boot and seq <= self.seq:
                raise ValueError
            restart = self.boot != boot
            if (
                restart
                or seq != self.seq + 1
                or (self.last is not None and now - self.last > 1.6)
            ):
                self.detector = Detector()
                self.history.clear()
                self.last = None
            self.drops = 0 if restart else self.drops + seq - self.seq - 1
            self.version, self.boot, self.seq = int(version), boot, seq
            self.slot, self.pending, self.report = slot.decode(), pending == b"1", now
            for row in rows:
                offset = ((rows[-1][0] - row[0]) % 2**32) / 1e6
                if offset > 1.6:
                    continue
                self.history.append((now - offset, self.detector.add(row), row[1]))
                self.last = now
            return self.version, self.pending

    def state(self, now):
        with self.lock:
            age = 999 if self.last is None else max(0, now - self.last)
            return {
                "age": age,
                "report_age": 999 if self.report is None else now - self.report,
                "version": self.version,
                "slot": self.slot,
                "pending": self.pending,
                "seq": self.seq,
                "drops": self.drops,
                "limit": self.detector.limit if age < 1 else None,
                "h": [
                    [now - t, v, r] for t, v, r in self.history if 0 <= now - t <= 30
                ],
            }


def candidate(directory, version):
    # The operator stages a single image; the board checks signature and version.
    try:
        n = int((directory / "release").read_text().strip())
        binary = directory / f"{n}.bin"
        if version < n < 10**9 and 0 < binary.stat().st_size <= 3 * 1024 * 1024:
            return binary
    except (OSError, ValueError):
        pass
    return None


class Server(http.server.ThreadingHTTPServer):
    def __init__(self, addr, handler, allowed, context=None):
        self.allowed = {ipaddress.ip_address(x) for x in allowed}
        self.context = context
        self.slots = threading.BoundedSemaphore(12)
        super().__init__(addr, handler)

    def verify_request(self, request, addr):
        return ipaddress.ip_address(addr[0]) in self.allowed and self.slots.acquire(
            False
        )

    def process_request_thread(self, request, client_address):
        try:
            request.settimeout(6)
            if self.context:
                request = self.context.wrap_socket(request, server_side=True)
            super().process_request_thread(request, client_address)
        except OSError:
            request.close()
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        print("Request interrupted", flush=True)


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def reply(self, status, data=b"", kind="application/octet-stream"):
        if status >= 400:
            self.close_connection = True
        self.send_response(status)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if data:
            self.wfile.write(data)


def load_nodes(root):
    registry = root / "rooms.json"
    labels = (
        json.loads(registry.read_text()) if registry.exists() else {"default": "Sensor"}
    )
    if not isinstance(labels, dict) or not 1 <= len(labels) <= 12:
        raise ValueError("Invalid room registry")
    nodes = {}
    for key, label in labels.items():
        if (
            not re.fullmatch("[a-z][a-z0-9_-]{0,31}", key)
            or not isinstance(label, str)
            or not 1 <= len(label.strip()) <= 64
        ):
            raise ValueError("Invalid room entry")
        folder = root if key == "default" else root / "nodes" / key
        token = (folder / "token").read_bytes().strip()
        if not re.fullmatch(b"[a-f0-9]{64}", token) or b"Bearer " + token in nodes:
            raise ValueError("Invalid or duplicate token")
        nodes[b"Bearer " + token] = (key, label, Stream(), folder)
    return nodes


def handlers(nodes, hosts):
    class Node(Handler):
        def identity(self):
            supplied = self.headers.get("Authorization", "").encode()
            match = None
            for token, (_, _, stream, folder) in nodes.items():
                if hmac.compare_digest(supplied, token):
                    match = stream, folder
            return match

        def do_POST(self):
            match = self.identity()
            if self.path != "/frame" or match is None:
                return self.reply(403)
            stream, directory = match
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 1 <= size <= 3000 or "Transfer-Encoding" in self.headers:
                    raise ValueError
                data = self.rfile.read(size)
                if len(data) != size:
                    raise ValueError
                version, pending = stream.ingest(data, time.monotonic())
            except ValueError:
                return self.reply(400)
            self.reply(200 if not pending and candidate(directory, version) else 204)

        def do_GET(self):
            match = self.identity()
            if self.path != "/firmware" or match is None:
                return self.reply(403)
            stream, directory = match
            binary = candidate(directory, stream.version)
            if binary is None:
                return self.reply(404)
            # A full image can take longer than the idle telemetry timeout.
            self.connection.settimeout(90)
            self.reply(200, binary.read_bytes())

    class View(Handler):
        def do_GET(self):
            if self.headers.get("Host") not in hosts:
                return self.reply(403)
            if self.path == "/":
                return self.reply(
                    200,
                    Path(__file__).with_name("watch.html").read_bytes(),
                    "text/html; charset=utf-8",
                )
            if self.path == "/rooms":
                now = time.monotonic()
                rooms = [
                    dict(id=key, name=label, **stream.state(now))
                    for key, label, stream, _ in nodes.values()
                ]
                return self.reply(200, json.dumps(rooms).encode(), "application/json")
            if self.path == "/state":
                # Keep the original display working during the rollout.
                stream = next(iter(nodes.values()))[2]
                return self.reply(
                    200,
                    json.dumps(stream.state(time.monotonic())).encode(),
                    "application/json",
                )
            self.reply(404)

    return Node, View


def main():
    root = Path(os.environ["C5_CONFIG"])
    settings = json.loads((root / "node.json").read_text())
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(root / "receiver.internal.pem", root / "tls.key")
    viewers = settings["viewers"]
    hosts = {f"{address}:50271" for address in viewers}
    node, view = handlers(load_nodes(root), hosts)
    servers = [
        Server((address, 50271), view, peers) for address, peers in viewers.items()
    ]
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    Server((settings["lan"], 8843), node, settings["sources"], ctx).serve_forever()


if __name__ == "__main__":
    main()
