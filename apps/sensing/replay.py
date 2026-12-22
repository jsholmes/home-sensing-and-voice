"""Deterministic replay of one anonymous, pre-labelled synthetic timeline."""

from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

from contracts.v1.sensing import (
    TTL,
    Context,
    Diary,
    Gap,
    Observation,
    Occupancy,
    Quality,
    Room,
    Signal,
    State,
)


def at(clock: str) -> datetime:
    return datetime.fromisoformat("2026-01-01T" + clock).replace(tzinfo=UTC)


def fixture() -> list[Observation]:
    # Dense heartbeats stand for continuous coverage. Missing heartbeats must
    # break continuity even if both surviving endpoints agree.
    result: list[Observation] = []

    def span(room: Room, kind: Signal, start: str, end: str | None = None) -> None:
        stamp = at(start)
        while stamp <= at(end or start):
            result.append(
                Observation(
                    type="observation",
                    schema=1,
                    site="demo",
                    room=room,
                    kind=kind,
                    at=stamp,
                    received=stamp,
                    session="s1",
                    source="sim1" if room == "a" else "sim2",
                    seq=len(result) + 1,
                )
            )
            stamp += timedelta(seconds=5)

    span("a", "awake", "10:00:00", "10:01:55")
    span("a", "possible_onset", "10:02:00", "10:04:55")
    span("a", "sleep", "10:05:00", "10:10:55")
    span("a", "transfer_start", "10:11:00")
    span("b", "transfer_end", "10:12:00")
    # A new room alone cannot establish the match. This explicitly labelled
    # signal summarizes the following minute of corroborating observations.
    span("b", "matched", "10:13:00")
    span("b", "sleep", "10:13:03", "10:38:58")
    span("b", "outage", "10:39:00")
    span("b", "ambiguous", "10:45:00", "10:46:55")
    span("b", "awake", "10:47:00", "11:05:00")
    return result


def visible(events: Iterable[Observation], now: datetime) -> list[Observation]:
    seen: dict[tuple[str, str, int], Observation] = {}
    for event in events:
        if event.received > now:
            continue
        key = (event.source, event.session, event.seq)
        if seen.setdefault(key, event) != event:
            raise ValueError("conflicting observation")
    return sorted(seen.values(), key=lambda e: (e.at, e.source, e.session, e.seq))


def context(events: Iterable[Observation], room: Room, now: datetime) -> Context:
    items = [e for e in visible(events, now) if e.room == room]
    latest = items[-1] if items else None
    last = next(
        (
            e.at
            for e in reversed(items)
            if e.kind not in ("outage", "ambiguous", "transfer_start")
        ),
        None,
    )
    expiry = last + TTL if last else None
    occupancy: Occupancy = "unknown"
    quality: Quality
    if not latest:
        quality = "missing"
    elif latest.kind == "outage":
        quality = "outage"
    elif latest.kind in ("ambiguous", "transfer_start"):
        quality = "uncertain"
    elif not expiry or expiry <= now:
        quality = "expired"
    else:
        quality = "usable"
        occupancy = "empty" if latest.kind == "empty" else "occupied"
    return Context(
        type="occupancy",
        schema=1,
        site="demo",
        as_of=now,
        room=room,
        source=latest.source if latest else None,
        quality=quality,
        occupancy=occupancy,
        last_observed=last,
        expires_at=expiry,
    )


def replay(events: Iterable[Observation], now: datetime) -> Diary:
    items = visible(events, now)
    last: datetime | None = None
    earliest: datetime | None = None
    latest: datetime | None = None
    away: datetime | None = None
    returned: datetime | None = None
    room: Room | None = None
    gaps: list[Gap] = []
    sessions: dict[str, str] = {}
    state: State = "unknown"
    for item in items:
        stamp, kind = item.at, item.kind
        restarted = sessions.get(item.source, item.session) != item.session
        sessions[item.source] = item.session
        if restarted:
            earliest = latest = away = returned = last = None
            gaps.clear()
            state = "unknown"
        # Only an explicitly corroborated, short transfer can span a blind interval.
        if (
            away
            and kind == "transfer_end"
            and room != item.room
            and not returned
            and away < stamp <= away + timedelta(seconds=90)
        ):
            returned = stamp
            room = item.room
            continue
        if (
            away
            and returned
            and kind == "matched"
            and item.room == room
            and returned <= stamp <= returned + timedelta(seconds=60)
        ):
            gaps.append(Gap(start=away, end=returned))
            away = returned = None
            state = "likely_asleep"
            last = stamp
            continue
        if away or room != item.room or (last and stamp >= last + TTL):
            earliest = latest = away = returned = None
            state = "unknown"
            gaps.clear()
        room = item.room
        if (
            kind == "transfer_start"
            and state == "likely_asleep"
            and last
            and stamp > last
        ):
            away = stamp
            state = "unknown"
        elif kind == "sleep" and earliest:
            if state != "likely_asleep":
                latest = stamp
            state = "likely_asleep"
            last = stamp
        elif kind == "possible_onset":
            if latest:
                earliest = None
            latest = None
            earliest = earliest or stamp
            gaps.clear()
            state = "unknown"
            last = stamp
        else:
            earliest = latest = None
            gaps.clear()
            state = "awake" if kind == "awake" else "unknown"
            if state == "awake":
                last = stamp

    expiry = last + TTL if last else None
    if not expiry or now >= expiry:
        state = "unknown"
    active = state == "likely_asleep"
    return Diary(
        type="diary",
        schema=1,
        site="demo",
        revision=len(items),
        state=state,
        as_of=now,
        last_observed=last,
        expires_at=expiry,
        onset_earliest=earliest if active else None,
        onset_latest=latest if active else None,
        gaps=tuple(gaps) if active else (),
        continuity=("inferred" if gaps else "observed") if active else "unknown",
    )
