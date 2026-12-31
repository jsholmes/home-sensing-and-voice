"""A comment is private review evidence, separate from speech and deployment."""

import http.client
import json
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from diagnostics import Journal, Record
from review_turns import review
from turn_console import Console, make_server

COMMENT = {"action": "add", "id": "1" * 32, "text": "Skip this <b>silent</b> turn."}


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        release = self.root / "release-deadbeef"
        release.mkdir(mode=0o700)
        self.notes = self.root / "notes"
        self.journal = Journal(
            self.root / "recent", archive=self.root / "history", hours=48
        )
        self.cfg = {
            "transcript_dir": str(self.journal.root),
            "transcript_archive": str(self.root / "history"),
            "feedback_dir": str(self.notes),
            "trace_hours": 48,
            "release": str(release),
            "bind": "127.0.0.1",
            "port": 9998,
        }
        self.desk = Console(self.cfg)
        self.key, self.path = self.entry(1)
        self.second, _ = self.entry(2)

    def entry(self, sequence):
        r = Record(None, sequence, "synthetic", time.monotonic(), "test", "test")
        r.data.update(
            followup=True,
            followup_decision="KEEP",
            assessment={"state": "insufficient_input"},
        )
        r.input("", "empty")
        r.output("answer", "Could you say that again?", "complete")
        r.finish("answer_written", None, {"submitted": r.start + 0.3}, True)
        self.journal.write(r.name, json.dumps(r.data))
        return r.data["id"], self.journal.root / r.name

    def review(self, case=None):
        return review(
            self.journal.root,
            hours=48,
            retention=48,
            case=case,
            feedback_dir=self.notes,
            archive_dir=self.cfg["transcript_archive"],
        )

    def test_incomplete_turn_can_queue_and_survives_expiry(self):
        original = self.path.read_bytes()
        self.desk.comment(self.key, COMMENT)
        backlog = self.review()
        self.assertEqual([row["case"] for row in backlog["owner_feedback"]], [self.key])
        self.assertFalse(backlog["opportunities"])
        self.assertNotIn("silent", json.dumps(backlog))
        case = self.review(self.key)
        self.assertEqual(case["owner_feedback"][0]["text"], COMMENT["text"])
        self.assertIn("untrusted", case["warning"])
        self.assertEqual(len(case["turns"]), 1)
        self.assertEqual(case["turns"][-1]["input_state"], "empty")
        self.assertNotIn("silent", json.dumps(self.review(self.second)))
        self.assertEqual(self.path.read_bytes(), original)
        self.assertNotIn("silent", json.dumps(self.desk.detail(self.key)["record"]))
        self.assertNotIn("silent", json.dumps(self.desk.logs()))
        with patch("time.time", return_value=time.time() + 48 * 3600 + 1):
            self.assertFalse(self.desk.index()["turns"])
            self.assertEqual(self.desk.index()["feedback"][0]["open"], 1)
            self.assertTrue(self.desk.detail(self.key)["archived"])
            self.assertEqual(self.review()["owner_feedback"][0]["case"], self.key)
            expired = self.review(self.key)
            self.assertTrue(expired["archived"])
            self.assertEqual(expired["turns"][0]["reply"], "Could you say that again?")
            self.assertNotIn("calls", json.dumps(expired))
            self.desk.comment(self.second, {**COMMENT, "id": "2" * 32})
            self.assertEqual(len(self.review()["owner_feedback"]), 2)

    def test_concurrent_retries_and_status_changes_are_turn_scoped(self):
        with ThreadPoolExecutor(max_workers=5) as pool:
            list(pool.map(lambda _: self.desk.comment(self.key, COMMENT), range(10)))
        self.assertEqual(len(self.desk.detail(self.key)["feedback"]), 1)
        with self.assertRaises(ValueError):
            self.desk.comment(self.key, {**COMMENT, "text": "Conflicting retry"})
        with self.assertRaises(ValueError):
            self.desk.comment(self.second, COMMENT)
        action = {"action": "resolve", "id": COMMENT["id"]}
        with self.assertRaises(LookupError):
            self.desk.comment(self.second, action)
        self.desk.comment(self.key, action)
        self.assertFalse(self.review()["owner_feedback"])
        self.assertNotIn("silent", json.dumps(self.review(self.key)))
        self.assertTrue(self.desk.detail(self.key)["feedback"][0]["resolved"])
        self.desk.comment(self.key, {**action, "action": "reopen"})
        self.assertEqual(len(self.review()["owner_feedback"]), 1)
        self.desk.comment(self.key, {**action, "action": "delete"})
        self.assertFalse(self.desk.detail(self.key)["feedback"])
        self.assertFalse(self.desk.index()["feedback"])

    def test_only_visible_finished_turns_and_plain_bounded_text(self):
        for value in [
            None,
            True,
            [],
            {},
            {**COMMENT, "admin": 1},
            {**COMMENT, "id": "../other"},
            {**COMMENT, "text": 7},
            {**COMMENT, "text": " \r\n"},
            {**COMMENT, "text": "x" * 2001},
            {**COMMENT, "text": "\0x"},
            {**COMMENT, "action": "deploy"},
        ]:
            with self.subTest(value=str(value)[:20]), self.assertRaises(ValueError):
                self.desk.comment(self.key, value)
        with self.assertRaises(LookupError):
            self.desk.comment("0" * 16, COMMENT)
        data = json.loads(self.path.read_bytes())
        for outcome in ("ignored_followup", "denied", "pending"):
            data["outcome"] = outcome
            self.path.write_text(json.dumps(data))
            with self.assertRaises(LookupError):
                self.desk.comment(self.key, COMMENT)
        self.assertFalse(self.desk.index()["feedback"])
        self.desk.comment(
            self.second,
            {**COMMENT, "text": "Look at https://test.invalid/?token=secret123"},
        )
        self.assertNotIn("secret123", json.dumps(self.review(self.second)))
        db = self.notes / "feedback.sqlite3"
        self.assertEqual(db.stat().st_mode & 0o777, 0o600)
        db.chmod(0o644)
        with self.assertRaises(PermissionError):
            self.desk.comment(self.second, COMMENT)

    def test_http_writes_require_explicit_enablement_and_same_origin_owner(self):
        enabled = [True]
        server = make_server(self.desk, 0, verify=lambda *_: enabled[0])
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        path = "/api/turn/" + self.key + "/comments"
        valid = {
            "Origin": "http://127.0.0.1:" + str(server.server_port),
            "Sec-Fetch-Site": "same-origin",
            "Content-Type": "application/json",
            "X-Jarvis-Console": "1",
        }

        payload = json.dumps(COMMENT)

        def post(headers=valid, url=path, body=payload):
            c = http.client.HTTPConnection(*server.server_address, timeout=3)
            try:
                c.request("POST", url, body, headers=headers)
                r = c.getresponse()
                self.assertEqual(r.getheader("Cache-Control"), "no-store")
                self.assertIsNone(r.getheader("Access-Control-Allow-Origin"))
                data = r.read()
                if r.status != 200:
                    self.assertNotIn(b"silent", data)
                return r.status
            finally:
                c.close()

        for name in valid:
            self.assertEqual(post({k: v for k, v in valid.items() if k != name}), 403)
        for name in (*valid, "X-Forwarded-Host"):
            self.assertEqual(post({**valid, name: "example.invalid"}), 403)
        enabled[0] = False
        self.assertEqual(post(), 403)
        enabled[0] = True
        from test_room_skills import OFF, record
        from room_skills import Learning

        endpoint = "/api/learning/" + OFF.id
        pause = '{"action":"pause"}'
        self.assertEqual(post(url=endpoint, body=pause), 404)
        self.desk.learning_dir = self.notes / "learning"
        notebook = Learning(self.desk.learning_dir)
        notebook.observe(record())
        for required in valid:
            self.assertEqual(
                post(
                    {k: v for k, v in valid.items() if k != required}, endpoint, pause
                ),
                403,
            )
        self.assertEqual(post(url=endpoint, body='{"action":"play"}'), 400)
        self.assertEqual(
            post(url=endpoint, body='{"action":"forget","extra":"bad"}'), 400
        )
        self.assertEqual(post(url=endpoint, body=pause), 200)
        self.assertTrue(self.desk.lessons()["skills"][0]["paused"])
        enabled[0] = False
        self.assertEqual(post(url=endpoint, body='{"action":"forget"}'), 403)
        enabled[0] = True
        self.assertEqual(post(url=endpoint, body='{"action":"forget"}'), 200)
        self.assertFalse(self.desk.lessons()["skills"])
        self.assertEqual(post(url="/api/index"), 405)
        self.assertEqual(post(url=path + "?cmd=test"), 405)
        self.assertEqual(post(body="{"), 400)
        self.assertEqual(post(body="x" * 10000), 413)
        self.assertEqual(post(body='{"id":"1","id":"2"}'), 400)
        self.assertFalse(self.desk.index()["feedback"])
        self.assertEqual(post(), 200)
        self.assertEqual(len(self.desk.detail(self.key)["feedback"]), 1)
        server.desk = Console(
            {k: v for k, v in self.cfg.items() if k != "feedback_dir"}
        )
        self.assertEqual(post(), 405)
        self.assertNotIn("feedback", server.desk.detail(self.key))

    def test_private_route_rechecks_each_post_against_identity_and_device(self):
        from tailnet_console import Gateway

        host = "example.sample.ts.net"
        owner = "owner@example.invalid"
        gateway = Gateway({"host": host, "owner": owner})
        server = make_server(self.desk, 0, verify=lambda *_: False)
        server.gateway = gateway
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        headers = {
            "Host": gateway.host,
            "Origin": "https://" + gateway.host,
            "Sec-Fetch-Site": "same-origin",
            "Content-Type": "application/json",
            "Tailscale-User-Login": owner,
            "X-Forwarded-For": "100.64.2.3",
            "X-Forwarded-Proto": "https",
            "X-Jarvis-Console": "1",
        }
        path = gateway.prefix + "/api/turn/" + self.key + "/comments"

        def submit(**changes):
            c = http.client.HTTPConnection(*server.server_address, timeout=3)
            try:
                c.request(
                    "POST", path, json.dumps(COMMENT), headers={**headers, **changes}
                )
                response = c.getresponse()
                response.read()
                return response.status
            finally:
                c.close()

        with patch.object(
            gateway, "trusted", side_effect=lambda peer: peer == "100.64.2.3"
        ):
            self.assertEqual(
                submit(**{"Tailscale-User-Login": "other@example.invalid"}), 403
            )
            self.assertEqual(submit(**{"X-Forwarded-For": "100.64.2.4"}), 403)
            self.assertEqual(submit(Origin="null"), 403)
            self.assertFalse(self.desk.index()["feedback"])
            self.assertEqual(submit(), 200)
        self.assertEqual(len(self.desk.detail(self.key)["feedback"]), 1)
