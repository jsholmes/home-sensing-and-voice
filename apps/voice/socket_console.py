"""Optional Linux owner view behind a separately supervised Tailscale Serve."""

from __future__ import annotations

import argparse
import ipaddress
import os
import signal
import socket
import socketserver
import struct
from pathlib import Path

if __package__:
    from .diagnostics import private_root
    from .tailnet_console import FAILURES, Gateway, status
    from .turn_console import Console, Handler, private_json
else:
    from diagnostics import private_root
    from tailnet_console import FAILURES, Gateway, status
    from turn_console import Console, Handler, private_json


class ServedGateway(Gateway):
    """One fixed Unix socket. The service user does not manage Tailscale."""

    def __init__(self, config, path: Path):
        super().__init__(config)
        self.prefix = ""
        self.target = "unix:" + str(path)

    def matches_host(self, headers):
        # On a Unix backend Serve rewrites Host and supplies the external
        # authority separately. Only the kernel-verified peer reaches here.
        return headers.get_all("Host") == ["localhost"] and headers.get_all(
            "X-Forwarded-Host"
        ) == [self.host]

    def trusted(self, peer):
        # The supervisor owns the foreground route. Check it and membership
        # on each request, including on reused connections.
        try:
            return self.route(status("serve")) and str(
                ipaddress.ip_address(peer)
            ) in self.addresses(status())
        except FAILURES:
            return False


def proxy_peer(client: socket.socket) -> bool:
    """Only the local root-owned daemon can supply proxy headers."""
    try:
        fmt = "iII"
        info = client.getsockopt(
            socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize(fmt)
        )
        pid, uid, _ = struct.unpack(fmt, info)
        return pid > 0 and uid == 0
    except (AttributeError, OSError, struct.error):
        return False


class SocketView(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True
    request_queue_size = 24

    def verify_request(self, request, _address):
        return proxy_peer(request)

    def handle_error(self, *_args):
        print("Private request failed", flush=True)

    def server_close(self):
        super().server_close()
        identity = getattr(self, "identity", None)
        if identity is not None:
            path, inode = identity
            self.identity = None
            if path.is_socket() and path.lstat().st_ino == inode:
                path.unlink()


def make_socket(desk, path: Path, gateway: ServedGateway):
    private_root(path.parent)
    if gateway.target != "unix:" + str(path):
        raise ValueError("Mismatched private socket")
    server = SocketView(str(path), Handler)
    try:
        server.identity = (path, path.lstat().st_ino)
        path.chmod(0o600)
        server.gateway = gateway
        server.desk = desk
        return server
    except BaseException:
        server.server_close()
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--socket", type=Path, required=True)
    args = parser.parse_args()
    if not hasattr(socket, "SO_PEERCRED") or os.getuid() == 0:
        parser.error("Run as the unprivileged console owner on Linux")
    os.umask(0o077)
    cfg = private_json(args.config)
    gateway = ServedGateway(cfg["tailnet"], args.socket)

    def stop(*_):
        raise SystemExit

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    with make_socket(Console(cfg), args.socket, gateway) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
