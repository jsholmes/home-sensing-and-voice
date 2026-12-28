"""One TCP connection per disposable decoder. Never follow camera redirects."""

import os
import select
import socket
import threading
from urllib.parse import urlsplit

AUTH_FAILED = 41
REDIRECT_BLOCKED = 42


def _relay(listener: socket.socket, destination: tuple[str, int]) -> None:
    # FFmpeg follows RTSP redirects even with a protocol whitelist. Pin the
    # upstream socket here and never pass a Location header to the demuxer.
    # Fail closed even for a match in binary data or across TCP reads.
    try:
        with listener:
            client, _ = listener.accept()
        with client, socket.create_connection(destination, timeout=5) as camera:
            client.settimeout(3)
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
    except OSError:
        return


def pinned_stream(url: str) -> str:
    """Keep the path and userinfo, substituting a single-use loopback port."""
    parts = urlsplit(url)
    assert parts.hostname
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    listener.settimeout(5)
    port = listener.getsockname()[1]
    threading.Thread(
        target=_relay, args=(listener, (parts.hostname, parts.port or 554)), daemon=True
    ).start()
    credentials, marker, _ = parts.netloc.rpartition("@")
    return parts._replace(netloc=f"{credentials}{marker}127.0.0.1:{port}").geturl()
