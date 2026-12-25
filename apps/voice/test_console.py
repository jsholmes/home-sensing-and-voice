"""Local synthetic operator view. No live capture, accounts, household data or model."""

import http.client
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from diagnostics import Journal, Record
from turn_console import Console, make_server
from turn_storage import write_audio


class ConsoleChecks(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.release = self.root / "release-00000000"
        self.release.mkdir(mode=0o700)
        self.journal = Journal(
            self.root / "recent",
            archive=self.root / "history",
            hours=48,
            record_audio=True,
        )
        self.cfg = {
            "transcript_dir": str(self.journal.root),
            "transcript_archive": str(self.root / "history"),
            "trace_hours": 48,
            "record_audio": True,
            "release": str(self.release),
            "title": "Test room",
            "bridge": "sample",
            "model": "voice",
            "assessment_model": "review",
            "bind": "127.0.0.1",
            "port": 9456,
        }
        self.desk = Console(self.cfg)
        self.row = Record(None, 1, "group", time.monotonic(), "voice", "asr")
        self.row.input("What is playing? <svg onload=example>", "complete")
        self.row.output("out", "Synthetic reply.", "complete")
        c = self.row.begin(
            "music", {"action": "status", "access_token": "private string"}, "model"
        )
        self.row.end(c, {"status": "ok"})
        self.row.finish(
            "answer_written",
            None,
            {
                "input_end": self.row.start + 1,
                "submitted": self.row.start + 1.1,
                "first_write": self.row.start + 2.2,
            },
            True,
        )
        self.key = self.row.data["id"]
        self.journal.write(self.row.name, json.dumps(self.row.data))
        write_audio(self.journal.root, self.row.name, b"\0\0" * 480, b"\0\0" * 640, 48)

    def test_different_lifetimes_and_search(self):
        summary = self.desk.index()
        self.assertEqual(summary["turns"][0]["id"], self.key)
        self.assertEqual(summary["turns"][0]["latency"], 1200)
        self.assertEqual(self.desk.audio(self.key, "in")[:4], b"RIFF")
        self.assertNotIn("private string", json.dumps(self.desk.detail(self.key)))
        self.assertEqual(self.desk.history(0, "reply")["rows"], [])
        with patch("time.time", return_value=time.time() + 172801):
            self.assertFalse(self.desk.index()["turns"])
            self.assertTrue(self.desk.detail(self.key)["archived"])
            self.assertNotIn("calls", self.desk.detail(self.key)["record"])
            self.assertEqual(
                self.desk.history(0, "sYNthetic")["rows"][0]["id"], self.key
            )
            self.assertEqual(self.desk.history(0, "'%")["rows"], [])
            with self.assertRaises(LookupError):
                self.desk.audio(self.key, "in")
        self.assertTrue((self.journal.root / self.row.name).exists())

    def test_no_ignored_content_or_unsafe_files(self):
        self.row.data.update(outcome="ignored_followup", followup_decision="STOP")
        (self.journal.root / self.row.name).write_text(json.dumps(self.row.data))
        self.assertFalse(self.desk.index()["turns"])
        self.assertEqual(self.desk.index()["ignored"], 1)
        with self.assertRaises(LookupError):
            self.desk.detail(self.key)
        with self.assertRaises(LookupError):
            self.desk.audio(self.key, "out")
        self.row.data.update(outcome="answer_written", followup_decision="KEEP")
        (self.journal.root / self.row.name).write_text(json.dumps(self.row.data))
        clip = next(self.journal.root.glob("*-in.wav"))
        clip.unlink()
        clip.symlink_to(self.journal.root / self.row.name)
        with self.assertRaises(LookupError):
            self.desk.audio(self.key, "in")
        p = self.journal.root / self.row.name
        p.chmod(0o644)
        self.assertEqual(self.desk.index()["skipped"], 1)
        with self.assertRaises(LookupError):
            self.desk.detail(self.key)

    def test_logs_are_projected(self):
        log = self.release / "bridge.log"
        log.write_text(
            "ready\nsensor fetch unavailable\ntrace with private string\n"
            + json.dumps(
                {
                    "type": "bridge_timing",
                    "sequence": 1,
                    "result": "answer_written",
                    "ms": {"input_end": 0, "first_write": 1120.4},
                    "extra": "private string",
                }
            )
            + "\n"
        )
        log.chmod(0o600)
        view = self.desk.logs()
        self.assertNotIn("private string", json.dumps(view))
        self.assertEqual(len(view["rows"]), 3)
        self.assertEqual(view["omitted"], 1)

    def test_browser_boundary(self):
        enabled = [True]
        server = make_server(self.desk, 0, verify=lambda *_: enabled[0])
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def request(path, method="GET", **headers):
            conn = http.client.HTTPConnection(*server.server_address, timeout=2)
            try:
                conn.request(method, path, headers=headers)
                r = conn.getresponse()
                self.assertEqual(r.getheader("Cache-Control"), "no-store")
                self.assertIn(
                    "frame-ancestors 'none'", r.getheader("Content-Security-Policy")
                )
                self.assertIsNone(r.getheader("Access-Control-Allow-Origin"))
                return r.status, r.read()
            finally:
                conn.close()

        auth = {"X-Jarvis-Console": "1"}
        self.assertEqual(request("/api/index")[0], 403)
        self.assertEqual(
            request("/api/index", Host="somewhere.example", **auth)[0], 403
        )
        self.assertEqual(
            request("/api/index", Origin="https://somewhere.example", **auth)[0], 403
        )
        self.assertEqual(
            request("/api/index", **{**auth, "Sec-Fetch-Site": "cross-site"})[0], 403
        )
        self.assertEqual(
            request("/api/index", **{**auth, "Tailscale-User-Login": "spoof"})[0], 403
        )
        self.assertEqual(request("/api/index", method="POST", **auth)[0], 405)
        for p in (
            "/settings",
            "/../pilot.json",
            "/api/turn/../env",
            "/api/audio/%2e%2e/out",
            "/api/audio/" + self.key + "/../out",
        ):
            self.assertEqual(request(p, **auth)[0], 404)
        self.assertEqual(request("/api/index", **auth)[0], 200)
        self.assertEqual(
            request("/api/audio/" + self.key + "/in", **auth)[1][:4], b"RIFF"
        )
        enabled[0] = False
        self.assertEqual(request("/api/index", **auth)[0], 403)

    def test_private_proxy_rechecks_both_identity_and_device_on_every_request(self):
        from tailnet_console import Gateway

        host = "example.sample.ts.net"
        owner = "owner@example.invalid"
        gateway = Gateway({"host": host, "owner": owner})
        server = make_server(self.desk, 0, verify=lambda *_: False)
        server.gateway = gateway
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        auth = {
            "X-Jarvis-Console": "1",
            "Host": host + ":9443",
            "Tailscale-User-Login": owner,
            "X-Forwarded-Proto": "https",
            "X-Forwarded-For": "100.64.2.3",
        }
        conn = http.client.HTTPConnection(*server.server_address, timeout=3)
        self.addCleanup(conn.close)

        def request(path, headers):
            conn.request("GET", path, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            self.assertNotIn(owner.encode(), raw)
            return resp.status

        route = gateway.prefix + "/api/index"
        with patch.object(
            gateway, "trusted", side_effect=lambda ip: ip == "100.64.2.3"
        ):
            for changed in [
                {"Tailscale-User-Login": "other@example.invalid"},
                {"Tailscale-User-Login": ""},
                {"X-Forwarded-For": "100.64.2.4"},
                {"X-Forwarded-For": "100.64.2.3, 100.64.2.4"},
                {"Host": host + ":10000"},
                {"X-Forwarded-Proto": "http"},
                {"Origin": "https://other.invalid"},
            ]:
                self.assertEqual(request(route, auth), 200)
                self.assertEqual(request(route, {**auth, **changed}), 403)
            self.assertEqual(request("/api/index", auth), 403)
            self.assertEqual(request("/wrong/api/index", auth), 403)
        self.assertEqual(request(route, auth), 403)

    def test_only_untagged_devices_owned_by_the_pinned_user(self):
        from tailnet_console import Gateway

        g = Gateway({"host": "example.sample.ts.net", "owner": "owner@example.invalid"})
        s = {
            "Self": {
                "UserID": 1,
                "DNSName": "example.sample.ts.net.",
                "TailscaleIPs": ["100.64.2.3"],
            },
            "User": {"1": {"LoginName": "owner@example.invalid"}},
            "BackendState": "Running",
            "Peer": {
                "a": {"UserID": 1, "TailscaleIPs": ["100.64.2.4"]},
                "b": {"UserID": 2, "TailscaleIPs": ["100.64.2.5"]},
                "c": {"UserID": 1, "TailscaleIPs": ["100.64.2.6"], "Tags": ["other"]},
            },
        }
        self.assertEqual(g.addresses(s), {"100.64.2.3", "100.64.2.4"})
        s["User"]["1"]["LoginName"] = "other@example.invalid"
        self.assertEqual(g.addresses(s), set())
