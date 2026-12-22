"""Offline multi-mic experiment. All effects are rows in a simulation database."""

import sqlite3
from dataclasses import dataclass

WINDOW_MS = 400
SKEW_MS = 80
ROOM_MARGIN = 15
MIN_QUALITY = 50


@dataclass(frozen=True, slots=True)
class Detection:
    request: str  # Unique only within one mic and boot
    mic: str
    heard_ms: int  # Aligned speech onset on one synthetic clock
    received_ms: int
    shape: tuple[int, ...]  # Eight synthetic energy bins, no samples
    quality: int  # 0..100, higher is better
    step: int  # Relative percentage points
    target: str | None = None  # Named explicitly in the command


@dataclass(frozen=True, slots=True)
class Reply:
    mic: str
    room: str | None
    level: int | None

    @property
    def clarify(self) -> bool:
        return self.room is None


def _pattern(shape: tuple[int, ...]) -> str:
    """Gain-invariant coarse envelope, solely for deterministic replay."""
    if (
        len(shape) != 8
        or any(type(v) is not int or not 0 <= v <= 65535 for v in shape)
        or min(shape) == max(shape)
    ):
        raise ValueError("invalid synthetic energy bins")
    return "".join(str(round(9 * v / max(shape))) for v in shape)


class Arbiter:
    """Route only after collecting a complete window. No actuator or sender."""

    def __init__(
        self, db: sqlite3.Connection, rooms: dict[str, str], site: str, epoch: str
    ):
        if (
            not site
            or not epoch
            or not rooms
            or not all(rooms)
            or not all(rooms.values())
        ):
            raise ValueError("missing simulation inventory")
        self.db, self.rooms, self.site, self.epoch = db, dict(rooms), site, epoch
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS fake_lights (
                       site TEXT, room TEXT, level INTEGER, PRIMARY KEY(site,room))""")
            db.execute("""CREATE TABLE IF NOT EXISTS decisions (
                       site TEXT, epoch TEXT, pattern TEXT, heard INTEGER,
                       mic TEXT, room TEXT, level INTEGER,
                       PRIMARY KEY(site,epoch,pattern,heard))""")
            db.execute("""CREATE TABLE IF NOT EXISTS captures (
                       site TEXT, epoch TEXT, mic TEXT, request TEXT,
                       PRIMARY KEY(site,epoch,mic,request))""")
            db.executemany(
                "INSERT OR IGNORE INTO fake_lights VALUES (?,?,50)",
                [(site, room) for room in set(self.rooms.values())],
            )

    def level(self, room: str) -> int:
        return self.db.execute(
            "SELECT level FROM fake_lights WHERE site=? AND room=?", (self.site, room)
        ).fetchone()[0]

    def _choose(self, group: list[Detection]) -> Reply:
        ordered = sorted(group, key=lambda d: (-d.quality, d.mic, d.request))
        best = ordered[0]
        clarify = Reply(best.mic, None, None)
        if (
            best.quality < MIN_QUALITY
            or len({(d.target, d.step) for d in ordered}) != 1
        ):
            return clarify
        room = best.target
        if room is None:
            room = self.rooms[best.mic]
            if any(
                self.rooms[d.mic] != room and best.quality - d.quality < ROOM_MARGIN
                for d in ordered
            ):
                return clarify
        elif room not in self.rooms.values():
            return clarify
        level = max(0, min(100, self.level(room) + best.step))
        return Reply(best.mic, room, level)

    def replay(self, detections: list[Detection]) -> list[Reply]:
        """One batch contains all detections through their decision deadlines."""
        groups: dict[tuple[str, int], list[Detection]] = {}
        for d in sorted(
            detections, key=lambda d: (d.heard_ms, d.received_ms, d.mic, d.request)
        ):
            if (
                d.mic not in self.rooms
                or not d.request
                or any(
                    type(v) is not int
                    for v in (d.quality, d.step, d.heard_ms, d.received_ms)
                )
                or d.heard_ms < 0
                or d.received_ms < d.heard_ms
                or not 0 <= d.quality <= 100
                or not 0 < abs(d.step) <= 100
            ):
                raise ValueError("invalid detection")
            pattern = _pattern(d.shape)
            key = next(
                (
                    k
                    for k in reversed(groups)
                    if k[0] == pattern and d.heard_ms - k[1] <= SKEW_MS
                ),
                (pattern, d.heard_ms),
            )
            if d.received_ms <= key[1] + WINDOW_MS:
                groups.setdefault(key, []).append(d)

        replies = []
        with self.db:
            for (pattern, heard), group in groups.items():
                # Write first to serialize the check and update across connections.
                fresh = []
                for d in group:
                    added = self.db.execute(
                        "INSERT OR IGNORE INTO captures VALUES (?,?,?,?)",
                        (self.site, self.epoch, d.mic, d.request),
                    )
                    if added.rowcount:
                        fresh.append(d)
                if (
                    not fresh
                    or self.db.execute(
                        """SELECT 1 FROM decisions WHERE site=? AND epoch=? AND pattern=?
                       AND heard BETWEEN ? AND ?""",
                        (
                            self.site,
                            self.epoch,
                            pattern,
                            heard - SKEW_MS,
                            heard + SKEW_MS,
                        ),
                    ).fetchone()
                ):
                    continue
                reply = self._choose(fresh)
                self.db.execute(
                    "INSERT INTO decisions VALUES (?,?,?,?,?,?,?)",
                    (
                        self.site,
                        self.epoch,
                        pattern,
                        heard,
                        reply.mic,
                        reply.room,
                        reply.level,
                    ),
                )
                if not reply.clarify:
                    self.db.execute(
                        "UPDATE fake_lights SET level=? WHERE site=? AND room=?",
                        (reply.level, self.site, reply.room),
                    )
                replies.append(reply)
        return replies


if __name__ == "__main__":
    from contextlib import closing

    with closing(sqlite3.connect(":memory:")) as db:
        router = Arbiter(db, {"near": "studio", "far": "hall"}, "demo", "session")
        captures = [
            Detection("1", "near", 1000, 1040, (2, 6, 10, 4, 2, 9, 3, 1), 90, 10),
            Detection("2", "far", 1010, 1020, (4, 12, 20, 8, 4, 18, 6, 2), 40, 10),
            Detection("3", "far", 1010, 1030, (8, 1, 5, 9, 3, 1, 7, 2), 92, -10),
        ]
        print("Three detections of two requests", router.replay(captures))
        print("Retry", router.replay(captures))
