"""Read-only public source evidence. No live configuration, credentials or deployment."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import urllib.request

REPO = "jsholmes/home-sensing-and-voice"
URL = f"https://github.com/{REPO}"
ORIGINS = {URL, URL + ".git", f"git@github.com:{REPO}.git", f"ssh://git@github.com/{REPO}.git"}
SOURCE = ("apps/voice", "contracts/v1", "requirements.lock")
LINK = re.compile(r"(?im)^\s*(?:close[sd]?|fix(?:es|ed)?|resolve[sd]?)\s+#([1-9]\d{0,9})\b")


class Rejected(Exception):
    """Only fixed, non-sensitive reasons should be returned to the caller."""


def require(ok, code):
    if not ok:
        raise Rejected(code)


def revision(value):
    require(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{40}", value), "invalid_revision")
    return value


def git(root, *args, data=None):
    # Never refresh the index, use local replacements or run a configured fsmonitor.
    result = subprocess.run(
        ["git", "--no-pager", "--no-replace-objects", "--no-optional-locks",
         "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", *args],
        cwd=root, env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
        input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=12,
    )
    require(result.returncode == 0, "git_check_failed")
    return result.stdout


def clean_head(root):
    require(Path(git(root, "rev-parse", "--show-toplevel").decode().strip()).resolve()
            == root.resolve(), "wrong_worktree")
    require(git(root, "remote", "get-url", "--all", "origin").decode().strip()
            in ORIGINS, "unexpected_origin")
    require(not git(root, "status", "--porcelain=v1", "--untracked-files=all",
                    "--ignore-submodules=none"), "pending_changes")
    return revision(git(root, "rev-parse", "HEAD").decode().strip())


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise Rejected("redirect_refused")


def github(path):
    # Public metadata only. No login, git remote URL, case data or checkout path is sent.
    request = urllib.request.Request(
        f"https://api.github.com/repos/{REPO}/{path}",
        headers={"Accept": "application/vnd.github+json", "User-Agent": "voice-source-check"},
    )
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=6) as stream:
        raw = stream.read(4_000_001)
    require(len(raw) <= 4_000_000, "oversize_response")
    return json.loads(raw)


def main_tip(get=github):
    obj = get("git/ref/heads/main")["object"]
    require(obj["type"] == "commit", "unexpected_ref")
    return revision(obj["sha"])


def merged_evidence(sha, audit, get=github):
    sha = revision(sha)
    matches = []
    for pr in get(f"commits/{sha}/pulls"):
        if not pr.get("merged_at") or pr["base"]["repo"]["full_name"] != REPO or pr["base"]["ref"] != "main":
            continue
        if pr["merge_commit_sha"] == sha:
            matches.append((pr, "main"))
        elif audit and pr["head"]["sha"] == sha and (pr["head"].get("repo") or {}).get("full_name") == REPO:
            matches.append((pr, pr["head"]["ref"]))
    require(len(matches) == 1, "need_one_merged_pr")
    pr, branch = matches[0]
    linked = LINK.search(pr.get("body") or "")
    require(linked, "no_closing_issue_reference")
    number = int(linked.group(1))
    issue = get(f"issues/{number}")
    require(issue["number"] == number and "pull_request" not in issue, "invalid_issue")
    runs = get(f"actions/workflows/test.yml/runs?event=push&head_sha={sha}&per_page=30")["workflow_runs"]
    candidates = [
        run for run in runs if run["event"] == "push" and run["head_sha"] == sha
        and run["head_branch"] == branch and run["head_repository"]["full_name"] == REPO
        and run["path"] == ".github/workflows/test.yml" and run["name"] == "Offline checks"
    ]
    require(candidates, "missing_exact_ci")
    latest = max(candidates, key=lambda v: (int(v["run_number"]), int(v["run_attempt"])))
    require(latest["status"] == "completed" and latest["conclusion"] == "success", "ci_not_green")
    return {"pull_request": int(pr["number"]), "issue": number, "run_id": int(latest["id"]),
            "run_attempt": int(latest["run_attempt"]), "merge": revision(pr["merge_commit_sha"])}


def inventory(root, sha, compare=False):
    """Hash only the tracked Git blobs. Never include untracked or ignored local files."""
    entries = []
    size = 0
    for entry in git(root, "ls-tree", "-rlz", revision(sha), "--", *SOURCE).split(b"\0"):
        if not entry:
            continue
        fields, name = entry.split(b"\t", 1)
        mode, kind, oid, length = fields.split()
        require(mode in (b"100644", b"100755") and kind == b"blob", "unsupported_source_entry")
        size += int(length)
        require(size <= 128 * 1024 * 1024, "source_too_large")
        entries.append((name.decode(), oid, int(length)))
    require(any(name.startswith("apps/voice/") for name, _, _ in entries), "no_voice_files")
    blobs = git(root, "cat-file", "--batch", data=b"".join(oid + b"\n" for _, oid, _ in entries))
    files, start = {}, 0
    for name, oid, length in entries:
        header = oid + b" blob " + str(length).encode() + b"\n"
        require(blobs.startswith(header, start), "blob_header_mismatch")
        start += len(header)
        blob = blobs[start:start + length]
        start += length + 1
        require(len(blob) == length and blobs[start - 1:start] == b"\n", "truncated_blob")
        if compare:
            local = root / name
            require(local.is_file() and local.resolve() == local and local.stat().st_size == length
                    and local.read_bytes() == blob, "working_bytes_differ")
        files[name] = hashlib.sha256(blob).hexdigest()
    require(len(blobs) == start, "extra_blob")
    return files


def check(root, *, audit=None, get=github):
    root = Path(root).resolve()
    head = clean_head(root)
    sha = head if audit is None else revision(audit)
    tip = main_tip(get)
    require(head == tip, "checkout_is_not_current_main")
    if audit is not None:
        git(root, "merge-base", "--is-ancestor", sha, tip)
    evidence = merged_evidence(sha, audit is not None, get)
    git(root, "merge-base", "--is-ancestor", evidence["merge"], tip)
    files = inventory(root, sha, compare=audit is None)
    digest = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    require(main_tip(get) == tip and clean_head(root) == head, "revision_changed_during_check")
    return {"mode": "release" if audit is None else "audit", "repository": REPO, "main": tip,
            "revision": sha, **evidence, "source_sha256": digest, "file_count": len(files), "files": files}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit", metavar="FULL_SHA", help="Inspect a published ancestor only")
    parser.add_argument("--files", action="store_true", help="Include the per-file SHA-256 inventory")
    args = parser.parse_args(argv)
    try:
        result = check(Path.cwd(), audit=args.audit)
    except Rejected as exc:
        print(f"Blocked: {exc}", file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
        print("Blocked: source or GitHub evidence unavailable", file=sys.stderr)
        return 1
    if not args.files:
        result.pop("files")
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
