"""One TCP connection per disposable decoder. Never follow camera redirects."""

import ipaddress
import os
import re
import secrets
import select
import socket
import threading
from urllib.parse import urlsplit

AUTH_FAILED = 41
REDIRECT_BLOCKED = 42


NETWORKS = tuple(
    map(
        ipaddress.IPv4Network,
        ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8"),
    )
)


def endpoint_for(key: str, url: str) -> tuple[str, int]:
    """Validate at configuration time and again at the network boundary."""
    paths = {
        "e331": {"/Preview_01_main", "/Preview_01_sub"},
        "c120": {"/stream1", "/stream2"},
        "wide": {"/stream1", "/stream2"},
        "tele": {"/stream6", "/stream7"},
    }
    if (
        not isinstance(url, str)
        or not re.fullmatch(r"rtsp://[!-~]+", url)
        or any(c in url for c in "#\\")
    ):
        raise ValueError("invalid URL")
    parts = urlsplit(url)
    address = ipaddress.IPv4Address(parts.hostname or "")
    if (
        not any(address in network for network in NETWORKS)
        or parts.netloc.count("@") > 1
        or parts.port == 0
        or "?" in url
        or parts.path not in paths[key]
    ):
        raise ValueError("invalid endpoint")
    return (str(address), parts.port or 554)


def _relay(listener: socket.socket, destination: tuple[str, int], nonce: str) -> None:
    # FFmpeg follows RTSP redirects even with a protocol whitelist. Pin the
    # upstream socket here and never pass a Location header to the demuxer.
    # Fail closed even for a match in binary data or across TCP reads.
    try:
        with listener:
            client, _ = listener.accept()
        with client:
            client.settimeout(3)
            # A different local process winning the accept race must never
            # acquire a forwarder to the camera. Authenticate before dialing.
            initial = b""
            while b"\r\n\r\n" not in initial:
                chunk = client.recv(4096)
                if not chunk or len(initial) + len(chunk) > 8192:
                    return
                initial += chunk
            if f"User-Agent: {nonce}".encode() not in initial.split(b"\r\n"):
                return
            with socket.create_connection(destination, timeout=5) as camera:
                camera.sendall(initial)
                _pump(client, camera)
    except OSError:
        return


def _pump(client: socket.socket, camera: socket.socket) -> None:
    tail = b""
    while True:
        readable, _, _ = select.select([client, camera], [], [], 8)
        if not readable:
            return
        for source in readable:
            data = source.recv(65536)
            if not data:
                return
            if source is camera:
                window = tail + data.lower()
                if b"location:" in window:
                    os._exit(REDIRECT_BLOCKED)
                tail = window[-8:]
                client.sendall(data)
            else:
                camera.sendall(data)


def pinned_stream(key: str, url: str) -> tuple[str, str]:
    """Keep the path and userinfo, substituting a single-use loopback port."""
    destination = endpoint_for(key, url)
    parts = urlsplit(url)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    listener.settimeout(5)
    port = listener.getsockname()[1]
    nonce = secrets.token_hex(24)
    threading.Thread(
        target=_relay,
        args=(listener, destination, nonce),
        daemon=True,
    ).start()
    credentials, marker, _ = parts.netloc.rpartition("@")
    return parts._replace(
        netloc=f"{credentials}{marker}127.0.0.1:{port}"
    ).geturl(), nonce
