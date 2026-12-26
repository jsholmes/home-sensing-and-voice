"""Private per-turn comments. Never append to a trace or change a verdict."""

import re
import time
from contextlib import closing
from datetime import UTC, datetime

if __package__:
    from .diagnostics import scrub
    from .turn_storage import PrivateDatabase
else:
    from diagnostics import scrub
    from turn_storage import PrivateDatabase


def iso(us):
    return datetime.fromtimestamp(us / 1_000_000, UTC).isoformat(
        timespec="microseconds"
    )


def validated(change):
    if (
        not isinstance(change, dict)
        or not isinstance(change.get("id"), str)
        or not re.fullmatch("[a-f0-9]{32}", change["id"])
    ):
        raise ValueError("Invalid comment identifier")
    action = change.get("action")
    if action == "add" and set(change) == {"id", "action", "text"}:
        text = change["text"]
        if (
            not isinstance(text, str)
            or not text.strip()
            or len(text) > 2000
            or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]", text)
        ):
            raise ValueError("Invalid comment")
        return action, change["id"], scrub(text.strip())
    if action in ("resolve", "reopen", "delete") and set(change) == {"id", "action"}:
        return action, change["id"], None
    raise ValueError("Invalid comment action")


class Feedback(PrivateDatabase):
    """Keep notes separately from both permanent speech and expiring diagnostics."""

    filename = "feedback.sqlite3"

    @staticmethod
    def initialize(db):
        db.execute("""CREATE TABLE IF NOT EXISTS feedback (
            id TEXT PRIMARY KEY, turn TEXT NOT NULL, started TEXT NOT NULL,
            followup INTEGER NOT NULL, created INTEGER NOT NULL, changed INTEGER NOT NULL,
            body TEXT NOT NULL, resolved INTEGER NOT NULL DEFAULT 0)""")
        db.execute("CREATE INDEX IF NOT EXISTS by_turn ON feedback(turn,created)")

    def change(self, record, change):
        if self.readonly:
            raise PermissionError("Review access is read only")
        key = record["id"]
        action, identifier, body = validated(change)
        with closing(self.connect()) as db, db:
            db.execute("PRAGMA secure_delete=ON")
            db.execute("BEGIN IMMEDIATE")
            now = time.time_ns() // 1000
            if action == "add":
                existing = db.execute(
                    "SELECT turn, body FROM feedback WHERE id=?", (identifier,)
                ).fetchone()
                if existing:
                    if existing != (key, body):
                        raise ValueError("Mismatched retry")
                    return
                if (
                    db.execute(
                        "SELECT COUNT(*) FROM feedback WHERE turn=?", (key,)
                    ).fetchone()[0]
                    >= 64
                ):
                    raise ValueError("Comment limit reached")
                db.execute(
                    """INSERT INTO feedback(id,turn,started,followup,created,changed,body)
                               VALUES (?,?,?,?,?,?,?)""",
                    (
                        identifier,
                        key,
                        record["started"],
                        int(record["followup"]),
                        now,
                        now,
                        body,
                    ),
                )
            elif action == "delete":
                db.execute(
                    "DELETE FROM feedback WHERE id=? AND turn=?", (identifier, key)
                )
            else:
                result = db.execute(
                    "UPDATE feedback SET resolved=?,changed=? WHERE id=? AND turn=?",
                    (int(action == "resolve"), now, identifier, key),
                )
                if not result.rowcount:
                    raise LookupError

    def comments(self, key, *, pending=False):
        with closing(self.connect()) as db:
            return [
                {
                    "id": identifier,
                    "at": iso(created),
                    "text": body,
                    "resolved": bool(resolved),
                }
                for identifier, created, body, resolved in db.execute(
                    """SELECT id,created,body,resolved FROM feedback WHERE turn=?
                           AND (?=0 OR resolved=0) ORDER BY created,id""",
                    (key, int(pending)),
                )
            ]

    def index(self, *, preview=False):
        """Only the owner console includes a brief excerpt. No text in the backlog."""
        with closing(self.connect()) as db:
            excerpts = (
                dict(
                    db.execute("""
                SELECT turn,SUBSTR(body,1,180) FROM (
                    SELECT turn,body,ROW_NUMBER() OVER (
                        PARTITION BY turn ORDER BY resolved,created DESC,id DESC
                    ) AS ordinal FROM feedback
                ) WHERE ordinal=1
            """)
                )
                if preview
                else {}
            )
            return [
                {
                    "case": key,
                    "started": started,
                    "open": opened,
                    "count": total,
                    "updated": iso(latest),
                    **({"preview": excerpts.get(key, "")} if preview else {}),
                }
                for key, started, opened, total, latest in db.execute(
                    """SELECT turn,MIN(started),SUM(1-resolved),COUNT(*),MAX(changed)
                           FROM feedback GROUP BY turn ORDER BY MAX(changed) DESC,turn"""
                )
            ]

    def stub(self, key):
        """A note remains accessible even when no caption qualified for the archive."""
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT started,followup FROM feedback WHERE turn=? LIMIT 1", (key,)
            ).fetchone()
        if row:
            return {
                "id": key,
                "started": row[0],
                "followup": bool(row[1]),
                "session": key,
                "user": {"text": "", "state": "unavailable"},
                "assistant": [],
            }
        return None
