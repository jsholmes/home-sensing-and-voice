"""Validate invented point-cloud frames and say whether they are still current.

An empty fresh frame, a stale frame and a missing stream are three different things.
Only a fresh frame supports any statement about now.
"""

from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, ValidationError

STALE_AFTER_MS = 1000  # A frame exactly this old is still fresh

Status = Literal["points", "empty", "stale", "missing"]
Receipt = Literal["accepted", "late", "rejected"]


class Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class Point(Strict):
    """Invented room coordinates in metres. Out of bounds is invalid, never clipped."""

    x: Annotated[float, Field(strict=True, ge=-3, le=3)]  # Left to right
    y: Annotated[float, Field(strict=True, ge=0, le=6)]  # Away from the sensor
    z: Annotated[float, Field(strict=True, ge=0, le=3)]  # Above the floor


class Frame(Strict):
    session: Annotated[str, Field(strict=True, min_length=1)]  # Changes on restart
    seq: Annotated[StrictInt, Field(ge=0)]
    acquired_ms: Annotated[StrictInt, Field(ge=0)]  # Same replay clock as receipt
    points: Annotated[tuple[Point, ...], Field(max_length=256)]

    @property
    def stale_from_ms(self) -> int:
        """First whole millisecond at which this frame no longer describes now."""
        return self.acquired_ms + STALE_AFTER_MS + 1


@dataclass(frozen=True, slots=True)
class View:
    status: Status
    frame: Frame | None  # Last accepted frame, possibly out of date
    age_ms: int | None  # Since acquisition, not arrival

    @property
    def current(self) -> tuple[Point, ...] | None:
        """Points that describe now. None is unknown, () is a fresh empty frame."""
        if self.frame is None or self.status not in ("points", "empty"):
            return None
        return self.frame.points


class Receiver:
    """Every call gives the receiver's own time in whole milliseconds. It must never
    run backwards, or a frame could look fresh before it was taken. A bad time is a
    caller error, so it raises and changes nothing. Bad frames are only counted."""

    def __init__(self) -> None:
        self.frame: Frame | None = None
        self.skipped = 0  # Sequence numbers passed over without an accepted frame
        self.late = 0  # Duplicate or older than the accepted frame
        self.rejected = 0  # Invalid, so nothing in the frame is trusted
        self.restarts = 0
        self._retired: set[str] = set()
        self._now_ms = 0

    def _advance(self, now_ms: int) -> None:
        if type(now_ms) is not int or now_ms < self._now_ms:
            raise ValueError("receiver time must be whole milliseconds, never earlier")
        self._now_ms = now_ms

    def receive(self, payload: object, now_ms: int) -> Receipt:
        """Accept a whole frame or none of it. Dropping only its bad points could
        make a damaged frame look emptier than it was."""
        self._advance(now_ms)
        try:
            new = Frame.model_validate(payload)
        except ValidationError:
            self.rejected += 1
            return "rejected"
        if new.acquired_ms > now_ms:
            self.rejected += 1
            return "rejected"

        old = self.frame
        if old is not None:
            same = new.session == old.session
            if (
                new.session in self._retired
                or new.acquired_ms <= old.acquired_ms
                or (same and new.seq <= old.seq)
            ):
                self.late += 1
                return "late"
            if same:
                self.skipped += new.seq - old.seq - 1
            else:
                self._retired.add(old.session)
                self.restarts += 1
        self.frame = new
        return "accepted"

    def view(self, now_ms: int) -> View:
        self._advance(now_ms)
        if self.frame is None:
            return View("missing", None, None)
        age = now_ms - self.frame.acquired_ms
        if now_ms >= self.frame.stale_from_ms:
            return View("stale", self.frame, age)
        return View("points" if self.frame.points else "empty", self.frame, age)
