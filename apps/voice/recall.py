"""Offline memory boundary. Nothing subscribes to conversations or writes by default."""

import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol

Scope = tuple[str, str]


def _identifier(value: object) -> bool:
    return (
        isinstance(value, str)
        and re.fullmatch(r"[a-zA-Z0-9_.-]{1,80}", value) is not None
    )


@dataclass(frozen=True, slots=True)
class Access:
    """Fresh trusted assertions per turn. The model must never supply these."""

    site: str
    authenticated_user: str | None = None
    candidates: tuple[str, ...] = ()
    private_output: bool = False

    def scope(self) -> Scope | None:
        user = self.authenticated_user
        if (
            user is not None
            and _identifier(user)
            and _identifier(self.site)
            and self.candidates == (user,)
            and self.private_output is True
        ):
            return self.site, user
        return None


@dataclass(frozen=True, slots=True)
class Memory:
    source: str
    topic: str
    summary: str
    created: float
    expires: float
    correction: str | None = None


@dataclass(frozen=True, slots=True)
class Recall:
    status: Literal["ok", "unavailable", "missing", "conflict"]
    memory: Memory | None = None


class Store(Protocol):
    """Only the trusted conversation service should own this backend."""

    def purge(self, now: float) -> None: ...
    def add(self, scope: Scope, memory: Memory) -> None: ...
    def find(self, scope: Scope, topic: str, now: float) -> list[Memory]: ...
    def correct(
        self, scope: Scope, source: str, summary: str, correction: str, now: float
    ) -> bool: ...
    def forget(self, scope: Scope, source: str) -> bool: ...


class SQLiteStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        with db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS memories (
                    site TEXT NOT NULL, owner TEXT NOT NULL, source TEXT NOT NULL,
                    topic TEXT NOT NULL, summary TEXT NOT NULL, created REAL NOT NULL,
                    expires REAL NOT NULL, correction TEXT,
                    PRIMARY KEY(site, owner, source)
                )""")

    def purge(self, now: float) -> None:
        with self.db:
            self.db.execute("DELETE FROM memories WHERE expires <= ?", (now,))

    def add(self, scope: Scope, memory: Memory) -> None:
        with self.db:
            added = self.db.execute(
                """INSERT INTO memories (site, owner, source, topic, summary, created, expires)
                    VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(site, owner, source) DO NOTHING""",
                (
                    *scope,
                    memory.source,
                    memory.topic,
                    memory.summary,
                    memory.created,
                    memory.expires,
                ),
            )
            if not added.rowcount:
                raise ValueError("source already stored, use an explicit correction")

    def find(self, scope: Scope, topic: str, now: float) -> list[Memory]:
        rows = self.db.execute(
            """SELECT source, topic, summary, created, expires, correction FROM memories
               WHERE site=? AND owner=? AND topic=? AND created<=? AND expires>?
               ORDER BY created DESC, rowid DESC""",
            (*scope, topic, now, now),
        )
        return [Memory(*row) for row in rows]

    def correct(
        self, scope: Scope, source: str, summary: str, correction: str, now: float
    ) -> bool:
        with self.db:
            changed = self.db.execute(
                """UPDATE memories SET summary=?, correction=?
                   WHERE site=? AND owner=? AND source=? AND created<=? AND expires>?""",
                (summary, correction, *scope, source, now, now),
            )
            return changed.rowcount == 1

    def forget(self, scope: Scope, source: str) -> bool:
        with self.db:
            return (
                self.db.execute(
                    "DELETE FROM memories WHERE site=? AND owner=? AND source=?",
                    (*scope, source),
                ).rowcount
                == 1
            )


def _summary(text: str) -> str:
    if not isinstance(text, str) or not text.strip() or len(text) > 512:
        raise ValueError("expected a short summary")
    return text.strip()


class Conversation:
    """One ephemeral conversation over a replaceable store of approved summaries."""

    def __init__(self, store: Store, clock: Callable[[], float] = time.time):
        self._store = store
        self._clock = clock
        self._scope: Scope | None = None
        self._topic: str | None = None

    def _enter(self, access: Access) -> Scope | None:
        scope = access.scope()
        if self._scope != scope:
            self._topic = None
            self._scope = scope
        return scope

    def _require(self, access: Access) -> Scope:
        scope = self._enter(access)
        if scope is None:
            raise PermissionError("private session required")
        return scope

    def remember(
        self, access: Access, topic: str, summary: str, *, source: str, ttl: int
    ) -> None:
        scope = self._require(access)
        if (
            not _identifier(source)
            or not _identifier(topic)
            or type(ttl) is not int
            or not 0 < ttl <= 365 * 86400
        ):
            raise ValueError("invalid source, topic or retention")
        now = self._clock()
        record = Memory(source, topic, _summary(summary), now, now + ttl)
        self._store.purge(now)
        self._store.add(scope, record)
        self._topic = topic

    def recall(self, access: Access, topic: str | None = None) -> Recall:
        scope = self._enter(access)
        if scope is None:
            return Recall("unavailable")
        key = self._topic if topic is None else topic
        self._topic = None
        if key is None or not _identifier(key):
            return Recall("missing")
        now = self._clock()
        self._store.purge(now)
        matches = self._store.find(scope, key, now)
        if not matches:
            return Recall("missing")
        if len({item.summary for item in matches}) > 1:
            return Recall("conflict")
        self._topic = key
        return Recall("ok", matches[0])

    def correct(
        self, access: Access, source: str, summary: str, *, correction: str
    ) -> bool:
        scope = self._require(access)
        if (
            not _identifier(source)
            or not _identifier(correction)
            or source == correction
        ):
            raise ValueError("expected distinct source and correction IDs")
        now = self._clock()
        self._store.purge(now)
        return self._store.correct(scope, source, _summary(summary), correction, now)

    def forget(self, access: Access, source: str) -> bool:
        scope = self._require(access)
        if not _identifier(source):
            raise ValueError("invalid source")
        self._topic = None
        return self._store.forget(scope, source)
