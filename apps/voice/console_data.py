"""Read-only journal views with optional, separately stored owner comments."""

from __future__ import annotations

import io
import json
import math
import os
import re
import stat
import time
import wave
from collections import Counter
from datetime import datetime

if __package__:
    from .diagnostics import FILENAME, files, private_root, scrub
    from .feedback import Feedback
    from .review_turns import OPPORTUNITIES, private_json, project, receipt
    from .room_skills import Learning, request_change
    from .turn_storage import Archive, accepted, text_only
else:
    from diagnostics import FILENAME, files, private_root, scrub
    from feedback import Feedback
    from review_turns import OPPORTUNITIES, private_json, project, receipt
    from room_skills import Learning, request_change
    from turn_storage import Archive, accepted, text_only

KEY = r"[a-f0-9]{16}"
RELEASE = re.compile("release-[0-9a-f]{8,40}")
MAX_LOG = 8 * 1024 * 1024
MAX_AUDIO = 3_400_000
PAGE = 75
BAD_DATA = (
    ValueError,
    TypeError,
    AttributeError,
    OSError,
    RecursionError,
    KeyError,
    OverflowError,
)


def safe_file(info, limit):
    return (
        info.st_uid == os.getuid()
        and stat.S_ISREG(info.st_mode)
        and not info.st_mode & 0o077
        and info.st_nlink == 1
        and 0 < info.st_size <= limit
    )


def read_bytes(path, limit):
    fd = os.open(path, os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        if not safe_file(os.fstat(fd), limit):
            raise ValueError("Unsafe file")
        data = f.read(limit + 1)
        if len(data) > limit:
            raise ValueError("Oversize file")
        return data


def duration(timing, start="input_end", end="first_write"):
    a, b = timing.get(start), timing.get(end)
    if all(type(n) in (float, int) and math.isfinite(n) for n in (a, b)) and b >= a:
        return round(b - a, 1)
    return None


def visible(d):
    return (
        d["outcome"] not in ("ignored_followup", "denied")
        and d.get("followup_decision", "KEEP") == "KEEP"
    )


def brief(d):
    block = text_only(d)
    return {
        "id": block["id"],
        "started": block["started"],
        "session": block["session"],
        "followup": block["followup"],
        "speech": block["user"]["text"],
        "reply": " ".join(p["text"] for p in block["assistant"]),
        "state": block["user"]["state"],
    }


def tracks(path, record):
    if not accepted(record):
        return {}
    result = {}
    for side in ("in", "out"):
        try:
            info = path.with_name(f"{path.stem}-{side}.wav").lstat()
        except OSError:
            continue
        if safe_file(info, MAX_AUDIO):
            result[side] = info.st_size
    return result


def summary(path, d):
    ts = int(FILENAME.fullmatch(path.name)[1]) / 1e6
    key = path.stem[-16:]
    r = project(d, ts, key)
    report = r["index"]
    review_state = report["assessment"]
    calls = [c for c in r["calls"] if c["layer"] == "model"]
    row = brief(d)
    row.update(
        outcome=report["outcome"],
        review={**review_state, **r["notes"]},
        flagged=review_state.get("verdict") in OPPORTUNITIES,
        signals=report["signals"],
        tools=calls,
        sequence=r["seq"],
        latency=duration(d.get("times_ms", {})),
        audio=tracks(path, d),
        revision=path.stat().st_mtime_ns,
    )
    if row["flagged"]:
        repair, revision = receipt(path, d)
        if repair:
            row.update(repair=repair, revision=max(row["revision"], revision))
    return row


def identifier(value):
    return (
        value
        if isinstance(value, str) and re.fullmatch(r"[A-Za-z_][\w.]{0,43}", value)
        else None
    )


def log_entry(line):
    """Drop stack frames, command lines, paths, unrecognised keys and free text."""
    messages = {
        "ready": "Bridge started",
        "sensor fetch unavailable": "Sensor fetch unavailable",
        "audio sent": "Audio sent",
        "KeyboardInterrupt": "Process stopped",
        "Traceback (most recent call last):": "Exception reported",
    }
    if line in messages:
        return {
            "event": messages[line],
            "kind": "warning"
            if line.startswith(("sensor", "Traceback"))
            else "service",
        }
    if re.fullmatch(r"reply ready \d{1,7}(\.\d{1,9})?", line):
        return {"event": line, "kind": "service"}
    if re.fullmatch(
        r"(?:bridge|private (?:trace unavailable|import skipped)) [a-zA-Z]{1,48}(?:Error|Exception)",
        line,
    ):
        return {"event": line, "kind": "warning"}
    if not line.startswith("{"):
        return None
    data = json.loads(line)
    if data.get("type") != "bridge_timing" or type(data["sequence"]) is not int:
        return None
    ms = {
        k: v
        for k, v in data["ms"].items()
        if identifier(k) and type(v) in (int, float) and math.isfinite(v)
    }
    result = identifier(data.get("result"))
    logged = None
    if isinstance(data.get("logged_at"), str):
        logged = datetime.fromisoformat(data["logged_at"]).isoformat()
    return scrub(
        {
            "kind": "timing",
            "event": result or "Unknown outcome",
            "sequence": data["sequence"],
            "path": identifier(data.get("path")),
            "failure": identifier(data.get("failure")),
            "logged_at": logged,
            "reused": data.get("reused")
            if isinstance(data.get("reused"), bool)
            else None,
            "ms": ms,
            "latency": duration(ms),
        }
    )


class Console:
    """Open only specific journal, history, WAV and timing files. No provider client."""

    def __init__(self, cfg):
        self.root = private_root(cfg["transcript_dir"])
        self.feedback = (
            Feedback(cfg["feedback_dir"]) if cfg.get("feedback_dir") else None
        )
        self.learning_dir = cfg.get("learning_dir")
        self.learning_socket = cfg.get("learning_socket")
        self.hours = cfg.get("trace_hours", 24)
        if type(self.hours) is not int or not 1 <= self.hours <= 48:
            raise ValueError("Invalid retention")
        self.archive = (
            Archive(cfg["transcript_archive"], readonly=True)
            if cfg.get("transcript_archive")
            else None
        )
        self.release = private_root(cfg["release"])
        if not RELEASE.fullmatch(self.release.name):
            raise ValueError("Invalid release")
        private_root(self.release.parent)
        self.endpoint = (cfg["bind"], cfg["port"])
        self.system = {
            key: cfg.get(key)
            for key in (
                "title",
                "bridge",
                "model",
                "assessment_model",
                "record_audio",
                "voice",
                "started_at",
                "asr",
                "catalog_model",
                "idle_seconds",
                "timezone",
            )
        }
        self.system.update(
            release=self.release.name[8:],
            hours=self.hours,
            permanent=self.archive is not None,
            learning=bool(self.learning_dir),
        )

    def lessons(self):
        if not self.learning_dir:
            raise LookupError
        return {
            **Learning(self.learning_dir, readonly=True).report(),
            "editable": bool(self.feedback),
        }

    def manage_lesson(self, sid, change):
        # The owner endpoint has no HA connection. On split services it can
        # only pass one bounded preference to the process owning the DB.
        if not self.learning_dir or not self.feedback:
            raise LookupError
        root = private_root(self.learning_dir)
        if self.learning_socket:
            request_change(self.learning_socket, sid, change)
        elif root.parent == self.feedback.folder:
            Learning(root).change(sid, change)
        else:
            raise LookupError
        return self.lessons()

    def index(self):
        turns = []
        skipped = ignored = waiting = 0
        for path in sorted(
            files(private_root(self.root), hours=self.hours), reverse=True
        ):
            try:
                d = private_json(path)
                if not visible(d):
                    if (
                        d.get("followup_decision") == "pending"
                        and d["outcome"] == "pending"
                    ):
                        waiting += 1
                    else:
                        ignored += 1
                    continue
                row = summary(path, d)
                datetime.fromisoformat(row["started"])
                json.dumps(row, allow_nan=False)
                turns.append(row)
            except BAD_DATA:
                skipped += 1
        return {
            "turns": turns,
            "ignored": ignored,
            "skipped": skipped,
            "waiting": waiting,
            "archive_count": self.archive.count() if self.archive else 0,
            "system": self.system,
            "coverage": dict(Counter(r["review"]["state"] for r in turns)),
            **(
                {"feedback": self.feedback.index(preview=True)} if self.feedback else {}
            ),
        }

    def history(self, offset, search):
        if not self.archive:
            return {"rows": [], "more": False}
        cutoff = int((time.time() - 3600 * self.hours) * 1e6) + 1
        rows = self.archive.page(
            before=cutoff, offset=offset, limit=PAGE + 1, search=search
        )
        return {
            "rows": [{**brief(r), "archived": True} for r in rows[:PAGE]],
            "more": len(rows) > PAGE,
        }

    def find(self, key):
        if not re.fullmatch(KEY, key):
            raise LookupError
        paths = [
            p
            for p in files(private_root(self.root), hours=self.hours)
            if p.stem[-16:] == key
        ]
        if not paths:
            return None, None
        if len(paths) != 1:
            raise LookupError
        path = paths[0]
        try:
            d = private_json(path)
            if not visible(d) or d["id"] != key:
                raise LookupError
            summary(path, d)
            return path, scrub(d)
        except BAD_DATA:
            raise LookupError from None

    def _detail(self, key):
        path, data = self.find(key)
        if path:
            expires = int(FILENAME.fullmatch(path.name)[1]) / 1e6 + 3600 * self.hours
            return {
                "record": data,
                "archived": False,
                "audio": tracks(path, data),
                "expires": expires,
            }
        if self.archive and (past := self.archive.get(key)):
            if past["id"] != key:
                raise LookupError
            return {"record": past, "archived": True, "audio": {}}
        if self.feedback and (stub := self.feedback.stub(key)):
            return {"record": stub, "archived": True, "missing": True, "audio": {}}
        raise LookupError

    def detail(self, key):
        result = self._detail(key)
        if self.feedback and (
            result["archived"] or result["record"].get("outcome") != "pending"
        ):
            result["feedback"] = self.feedback.comments(key)
        return result

    def comment(self, key, change):
        if not self.feedback:
            raise LookupError
        result = self._detail(key)
        if result["record"].get("outcome") == "pending":
            raise LookupError
        self.feedback.change(result["record"], change)
        return {
            "feedback": self.feedback.comments(key),
            "index": self.feedback.index(preview=True),
        }

    def audio(self, key, side):
        path, d = self.find(key)
        if not path or side not in ("in", "out") or not accepted(d):
            raise LookupError
        try:
            raw = read_bytes(path.with_name(f"{path.stem}-{side}.wav"), MAX_AUDIO)
            rate = 16000 if side == "in" else 24000
            with wave.open(io.BytesIO(raw), "rb") as clip:
                if (
                    (clip.getnchannels(), clip.getsampwidth(), clip.getframerate())
                    != (1, 2, rate)
                    or clip.getnframes() < 1
                    or len(raw) != 44 + 2 * clip.getnframes()
                ):
                    raise ValueError("Invalid audio")
            return raw
        except (*BAD_DATA, wave.Error, EOFError):
            raise LookupError from None

    def logs(self):
        rows = []
        omitted = unreadable = 0
        groups = []
        for folder in private_root(self.release.parent).iterdir():
            if not RELEASE.fullmatch(folder.name):
                continue
            try:
                file = private_root(folder) / "bridge.log"
                groups.append((file.lstat().st_mtime, file))
            except OSError:
                unreadable += 1
            except ValueError:
                unreadable += 1
        for _, file in sorted(groups, reverse=True):
            try:
                lines = (
                    read_bytes(file, MAX_LOG).decode("utf-8", "replace").splitlines()
                )
            except BAD_DATA:
                unreadable += 1
                continue
            for i in range(len(lines) - 1, -1, -1):
                try:
                    row = log_entry(lines[i])
                except BAD_DATA:
                    row = None
                if row:
                    rows.append({**row, "release": file.parent.name[8:], "line": i + 1})
                else:
                    omitted += 1
        return {"rows": rows, "omitted": omitted, "unreadable": unreadable}
