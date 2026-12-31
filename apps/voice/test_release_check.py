"""Local Git histories and synthetic GitHub responses only."""
from hashlib import sha256
from pathlib import Path
import subprocess
import tempfile
import unittest
import unittest.mock

import release_check as release


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name).resolve()
        self.git("init", "-b", "main")
        self.git("remote", "add", "origin", release.URL + ".git")
        self.file = self.repo / "apps/voice/source.py"
        self.file.parent.mkdir(parents=True)
        self.file.write_text("level = 1\n")
        self.snapshot("synthetic first revision")
        self.old = self.git("rev-parse", "HEAD")
        self.file.write_text("level = 2\n")
        self.snapshot("synthetic main revision")
        self.head = self.git("rev-parse", "HEAD")
        self.tip = self.head
        origin = {"full_name": release.REPO}
        self.pr = {
            "number": 2, "merged_at": "2026-01-01T00:00:01Z",
            "base": {"ref": "main", "repo": origin},
            "head": {"sha": self.old, "ref": "example", "repo": origin},
            "merge_commit_sha": self.head, "body": "Closes #1.",
        }
        self.issue = {"number": 1, "state": "closed"}
        self.ci = {
            "name": "Offline checks", "event": "push", "head_sha": self.head,
            "head_branch": "main", "head_repository": origin,
            "run_number": 3, "run_attempt": 1, "status": "completed",
            "conclusion": "success", "id": 18, "path": ".github/workflows/test.yml",
        }
        self.runs = [self.ci]
        self.calls = []

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
             "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args],
            cwd=self.repo, text=True, stderr=subprocess.DEVNULL,
        ).strip()

    def snapshot(self, message):
        # Plumbing only. Keep synthetic commits independent of local commit hooks.
        self.git("add", ".")
        parent = ("-p", "HEAD") if hasattr(self, "old") else ()
        oid = self.git("commit-tree", self.git("write-tree"), *parent, "-m", message)
        self.git("update-ref", "HEAD", oid)

    def get(self, path):
        self.calls.append(path)
        if path == "git/ref/heads/main":
            return {"object": {"type": "commit", "sha": self.tip}}
        if path in (f"commits/{self.head}/pulls", f"commits/{self.old}/pulls"):
            return [self.pr]
        if path == "issues/1":
            return self.issue
        if path.startswith("actions/workflows/test.yml/runs?"):
            return {"workflow_runs": self.runs}
        raise AssertionError(path)

    def verify(self, audit=None):
        return release.check(self.repo, audit=audit, get=self.get)

    def test_current_evidence_is_bound_to_bytes_and_clean_head(self):
        report = self.verify()
        self.assertEqual(report["mode"], "release")
        self.assertEqual(report["revision"], self.head)
        self.assertEqual(report["pull_request"], 2)
        self.assertEqual(report["issue"], 1)
        self.assertEqual(report["run_id"], 18)
        self.assertEqual(report["files"]["apps/voice/source.py"], sha256(self.file.read_bytes()).hexdigest())
        self.assertEqual(report, self.verify())
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_local_modification_and_stale_main_cannot_pass(self):
        self.tip = self.old
        with self.assertRaises(release.Rejected):
            self.verify()
        self.tip = self.head
        self.file.write_text("altered")
        with self.assertRaises(release.Rejected):
            self.verify()
        self.git("update-index", "--assume-unchanged", "apps/voice/source.py")
        self.assertEqual(self.git("status", "--porcelain"), "")
        with self.assertRaises(release.Rejected):
            self.verify()

    def test_foreign_origin_and_untracked_fail_before_network(self):
        untracked = self.repo / "unknown"
        untracked.touch()
        with self.assertRaises(release.Rejected):
            self.verify()
        untracked.unlink()
        self.git("remote", "set-url", "origin", "https://example.invalid/other")
        with self.assertRaises(release.Rejected):
            self.verify()
        self.assertEqual(self.calls, [])

    def test_historical_is_a_separate_audit_with_its_own_checks(self):
        with self.assertRaises(release.Rejected):
            self.verify(self.old)
        self.ci.update(head_sha=self.old, head_branch="example")
        audit = self.verify(self.old)
        self.assertEqual(audit["mode"], "audit")
        self.assertEqual(audit["revision"], self.old)
        self.assertEqual(audit["main"], self.head)
        self.assertEqual(audit["files"]["apps/voice/source.py"], sha256(b"level = 1\n").hexdigest())
        for value in ["HEAD", self.old[:7], "-v", self.old + "\n", "a" * 40]:
            with self.assertRaises(release.Rejected):
                self.verify(value)

    def test_link_must_be_a_real_local_issue_on_a_merged_pr(self):
        for change in [
            {"merged_at": None}, {"merge_commit_sha": self.old}, {"body": "Mentions #1"},
            {"body": "Closes someone/another#1"}, {"base": {"ref": "dev", "repo": self.pr["base"]["repo"]}},
            {"base": {"ref": "main", "repo": {"full_name": "elsewhere/code"}}},
        ]:
            with self.subTest(change=change), unittest.mock.patch.dict(self.pr, change):
                with self.assertRaises(release.Rejected):
                    self.verify()
        self.issue["pull_request"] = {"url": "ignored"}
        with self.assertRaises(release.Rejected):
            self.verify()

    def test_green_on_another_sha_fork_branch_or_event_is_insufficient(self):
        for change in [
            {"head_sha": self.old}, {"head_branch": "other"}, {"event": "pull_request"},
            {"head_repository": {"full_name": "elsewhere/code"}}, {"status": "in_progress"},
            {"conclusion": "failure"}, {"path": ".github/workflows/other.yml"},
        ]:
            with self.subTest(change=change), unittest.mock.patch.dict(self.ci, change):
                with self.assertRaises(release.Rejected):
                    self.verify()
        self.runs.append(dict(self.ci, run_number=4, conclusion="cancelled"))
        with self.assertRaises(release.Rejected):
            self.verify()

    def test_main_cannot_advance_while_evidence_is_read(self):
        def racing_get(path):
            response = self.get(path)
            self.tip = self.old
            return response

        with self.assertRaises(release.Rejected):
            release.check(self.repo, get=racing_get)

    def test_no_voice_symlinks_or_local_overlay_in_inventory(self):
        self.file.unlink()
        self.file.symlink_to("../other")
        self.snapshot("replace with symlink")
        self.tip = self.head = self.git("rev-parse", "HEAD")
        self.pr.update(merge_commit_sha=self.head)
        self.ci.update(head_sha=self.head)
        with self.assertRaises(release.Rejected):
            self.verify()
