"""No real network, user data or Serve configuration."""

import struct
import tempfile
import unittest
from http.client import HTTPMessage
from pathlib import Path
from unittest.mock import Mock, patch

import socket_console as sc


class SocketTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.path = self.root / "view.sock"
        self.gate = sc.ServedGateway(
            {"host": "example.sample.ts.net", "owner": "owner@example.invalid"},
            self.path,
        )
        self.route = {
            "TCP": {"9443": {"HTTPS": True}},
            "Web": {
                self.gate.host: {"Handlers": {"/": {"Proxy": f"unix:{self.path}"}}}
            },
        }
        self.machine = {
            "BackendState": "Running",
            "Self": {
                "UserID": 1,
                "DNSName": self.gate.hostname + ".",
                "TailscaleIPs": ["100.64.2.3"],
            },
            "User": {"1": {"LoginName": self.gate.owner}},
        }

    def test_route_and_owner_are_independent(self):
        state = {"Foreground": {"test": self.route}}
        with patch.object(
            sc, "status", side_effect=lambda *args: state if args else self.machine
        ):
            self.assertTrue(self.gate.trusted("100.64.2.3"))
            self.assertFalse(self.gate.trusted("100.64.2.4"))
            self.machine["Self"]["Tags"] = ["test"]
            self.assertFalse(self.gate.trusted("100.64.2.3"))
            self.machine["Self"]["Tags"] = []
            state["AllowFunnel"] = {self.gate.host: True}
            self.assertFalse(self.gate.trusted("100.64.2.3"))
            del state["AllowFunnel"]
            self.route["Web"][self.gate.host]["Handlers"]["/"]["Proxy"] = (
                "unix:/elsewhere"
            )
            self.assertFalse(self.gate.trusted("100.64.2.3"))
        with patch.object(sc, "status", side_effect=OSError):
            self.assertFalse(self.gate.trusted("100.64.2.3"))

    def test_unix_backend_requires_one_exact_forwarded_host(self):
        h = HTTPMessage()
        h["Host"] = "localhost"
        h["Tailscale-User-Login"] = self.gate.owner
        h["X-Forwarded-For"] = "100.64.2.3"
        h["X-Forwarded-Proto"] = "https"
        with patch.object(self.gate, "trusted", return_value=True):
            self.assertFalse(self.gate.accept(h, "/"))
            h["X-Forwarded-Host"] = self.gate.host
            self.assertTrue(self.gate.accept(h, "/"))
            h["X-Forwarded-Host"] = self.gate.host
            self.assertFalse(self.gate.accept(h, "/"))
            del h["X-Forwarded-Host"]
            h["X-Forwarded-Host"] = "other.invalid:9443"
            self.assertFalse(self.gate.accept(h, "/"))
            h.replace_header("X-Forwarded-Host", self.gate.host)
            h.replace_header("Host", "other.invalid")
            self.assertFalse(self.gate.accept(h, "/"))
            h.replace_header("Host", "localhost")
            h["Host"] = "localhost"
            self.assertFalse(self.gate.accept(h, "/"))

    def test_fail_closed_on_unexpected_socket_peer(self):
        client = Mock()
        with patch.object(sc.socket, "SO_PEERCRED", 17, create=True):
            for pid, uid, allowed in [(55, 0, True), (55, 501, False), (0, 0, False)]:
                client.getsockopt.return_value = struct.pack("iII", pid, uid, 0)
                self.assertIs(sc.proxy_peer(client), allowed)
            client.getsockopt.return_value = b""
            self.assertFalse(sc.proxy_peer(client))
            client.getsockopt.side_effect = OSError
            self.assertFalse(sc.proxy_peer(client))

    def test_private_parent_and_socket_ownership(self):
        self.root.chmod(0o755)
        with self.assertRaises(PermissionError):
            sc.make_socket(None, self.path, self.gate)
        self.root.chmod(0o700)
        with sc.make_socket(None, self.path, self.gate):
            self.assertTrue(self.path.is_socket())
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(OSError):
                sc.make_socket(None, self.path, self.gate)
        self.assertFalse(self.path.exists())
        self.path.write_text("keep")
        with self.assertRaises(OSError):
            sc.make_socket(None, self.path, self.gate)
        self.assertEqual(self.path.read_text(), "keep")
