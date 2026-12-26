"""Opt-in, owner-only text history and short-lived PCM. No service clients."""

import json
import os
import sqlite3
import stat
import tempfile
import time
import wave
from contextlib import closing
from pathlib import Path

if __package__:
    from .diagnostics import FILENAME, private_root, scrub
else:
    from diagnostics import FILENAME, private_root, scrub


def accepted(data):
    """A finished paired request that reached the model and passed any gate."""
    return (
        data.get("outcome")
        in {
            "answer_written",
            "aborted",
            "interrupted",
            "partial_with_cue",
            "cue_written",
            "reply_unclaimed",
        }
        and data.get("followup_decision", "KEEP") == "KEEP"
        and "submitted" in data.get("times_ms", {})
        and bool(data.get("finished"))
    )


def text_only(data):
    def caption(part):
        if not isinstance(part.get("text"), str) or not isinstance(
            part.get("state"), str
        ):
            raise TypeError("Invalid caption")
        return {"text": part["text"], "state": part["state"]}

    row = {k: data[k] for k in ("id", "session", "started", "followup")}
    if (
        not all(isinstance(row[k], str) for k in ("id", "session", "started"))
        or type(row["followup"]) is not bool
    ):
        raise ValueError("Invalid record")
    row["user"] = caption(data["user"])
    row["assistant"] = [caption(part) for part in data["assistant"]]
    return scrub(row)


class PrivateDatabase:
    """Open only a fixed, owner-only file in a protected directory."""

    def __init__(self, folder, *, readonly=False):
        self.folder = private_root(folder, create=not readonly)
        self.path = self.folder / self.filename
        self.readonly = readonly
        if not readonly:
            try:
                fd = os.open(
                    self.path,
                    os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
                    0o600,
                )
            except FileExistsError:
                pass
            else:
                os.close(fd)
            with closing(self.connect()) as db, db:
                self.initialize(db)
        else:
            self.check()

    def check(self):
        private_root(self.folder)
        info = self.path.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
            or info.st_nlink != 1
        ):
            raise PermissionError("Unsafe history file")

    def connect(self):
        self.check()
        mode = "ro" if self.readonly else "rw"
        db = sqlite3.connect(f"{self.path.as_uri()}?mode={mode}", uri=True, timeout=2)
        db.execute("PRAGMA trusted_schema=OFF")
        return db


class Archive(PrivateDatabase):
    """Only spoken text, caption completeness and the minimum grouping keys."""

    filename = "transcripts.sqlite3"

    @staticmethod
    def initialize(db):
        db.execute(
            "CREATE TABLE IF NOT EXISTS transcripts (id TEXT PRIMARY KEY, stamp INTEGER NOT NULL, body TEXT NOT NULL)"
        )
        db.execute(
            "CREATE INDEX IF NOT EXISTS time_index ON transcripts(stamp DESC, id DESC)"
        )

    def save(self, name, record):
        if not accepted(record):
            return
        match = FILENAME.fullmatch(name)
        if not match or not name.endswith("-" + record["id"] + ".json"):
            raise ValueError("Mismatched record")
        projected = text_only(record)
        if not any(
            part["text"] for part in [projected["user"], *projected["assistant"]]
        ):
            return
        body = json.dumps(projected, ensure_ascii=False)
        with closing(self.connect()) as db, db:
            db.execute(
                """INSERT INTO transcripts VALUES (?,?,?)
                ON CONFLICT(id) DO UPDATE SET body=excluded.body
                WHERE transcripts.stamp=excluded.stamp AND transcripts.body!=excluded.body""",
                (record["id"], int(match[1]), body),
            )

    def get(self, key):
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT body FROM transcripts WHERE id=?", (key,)
            ).fetchone()
            return text_only(json.loads(row[0])) if row else None

    def page(self, *, before=2**63 - 1, limit=100, offset=0, search=""):
        """Search only dialogue. Bind all terms and return newest first."""

        def matches(body):
            r = json.loads(body)
            return any(
                search.casefold() in part["text"].casefold()
                for part in [r["user"], *r["assistant"]]
            )

        with closing(self.connect()) as db:
            db.create_function("matches", 1, matches)
            return [
                text_only(json.loads(row[0]))
                for row in db.execute(
                    """SELECT body FROM transcripts WHERE stamp < ? AND (?='' OR matches(body))
                ORDER BY stamp DESC, id DESC LIMIT ? OFFSET ?""",
                    (before, search, limit, offset),
                )
            ]

    def count(self):
        with closing(self.connect()) as db:
            return db.execute("SELECT COUNT(*) FROM transcripts").fetchone()[0]


def write_audio(folder, name, mic, reply, hours):
    match = FILENAME.fullmatch(name)
    if not match or int(match[1]) <= (time.time() - hours * 3600) * 1e6:
        raise ValueError("Invalid recording")
    root = private_root(folder)
    for side, pcm, rate, seconds in (("in", mic, 16000, 20), ("out", reply, 24000, 70)):
        if not pcm:
            continue
        if len(pcm) % 2 or len(pcm) > 2 * rate * seconds:
            raise ValueError("Invalid PCM")
        fd, tmp = tempfile.mkstemp(dir=root, prefix=".pending-")
        try:
            with os.fdopen(fd, "wb") as dst, wave.open(dst, "wb") as out:
                out.setparams((1, 2, rate, 0, "NONE", ""))
                out.writeframes(pcm)
            os.replace(tmp, root / f"{name[:-5]}-{side}.wav")
        finally:
            Path(tmp).unlink(missing_ok=True)
