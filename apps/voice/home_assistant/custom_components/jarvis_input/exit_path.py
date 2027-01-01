"""A taught local path plus an optional, separately checked room shutdown."""

from __future__ import annotations

import asyncio
from time import monotonic as clock
from . import light_memory as lights, viewing
from .home_model import Refusal

require = lights.require
TTL = 120
# The link permits 9 seconds. Keep the whole 5.65-second controller window
# plus scheduling margin. Never start lighting on the last fraction of a second.
CUTOFF = 8.5
SHUTDOWN = 5.85
MIN_LIGHT = 0.85


class Paths(lights.Book):
    """The independent private store contains no controller action or room name."""

    def __init__(self, store):
        super().__init__(store)
        self.preview = {}


def lit(targets):
    return {k: v for k, p in targets.items() if (v := lights.level(p))}


def stamp(house, targets):
    return {k: lights.signature(house, p) for k, p in targets.items()}


def verify(turn, held):
    lights.check(turn)
    require(viewing.resources(turn) == held and held[3] == 3, "changed")
    require(turn.house.policy.get("playback") is True, "blocked")


def details(targets, values):
    return dict(
        lamps=len(values),
        levels=sorted(values.values()),
        changes=sum(lights.level(targets[k]) < v for k, v in values.items()),
    )


async def handle(turn, args):
    deadline = clock() + CUTOFF
    action = args.get("action")
    require(
        set(args) == {"action"}
        and action in ("teach", "save", "forget", "preview", "light", "end"),
        "invalid",
    )
    house = turn.house
    book = house.paths
    require(book is not None, "not_configured")
    held = viewing.resources(turn)
    verify(turn, held)
    origin = turn.origin
    with house.reserve(["path:" + lights.digest(origin)]):
        if action == "forget":
            book.preview.pop(origin, None)
            await book.change(turn, lights.LAST, None)
            return dict(status="ok", forgotten=True)
        existing = (await book.read(turn)).get(lights.LAST)
        verify(turn, held)
        if action not in ("teach", "save"):
            require(existing, "path_missing")
        step, targets = lights.points(house)
        with house.reserve(
            [*(p.eid for p in targets.values()), *(held[0] if action == "end" else ())]
        ):
            verify(turn, held)
            if action == "teach":
                book.preview.pop(origin, None)
                selected = lit(targets)
                require(1 <= len(selected) <= 8, "need_path_lights")
                book.preview[origin] = (clock(), held, stamp(house, targets))
                return dict(
                    status="ok",
                    preview=True,
                    expires_in=TTL,
                    replaces=bool(existing),
                    **details(targets, selected),
                )
            if action == "save":
                preview = book.preview.pop(origin, None)
                require(
                    preview
                    and 0 <= clock() - preview[0] < TTL
                    and preview[1:] == (held, stamp(house, targets)),
                    "preview_first",
                )
                selected = lit(targets)
                require(1 <= len(selected) <= 8, "need_path_lights")
                await book.change(turn, lights.LAST, selected)
                return dict(status="ok", saved=True, **details(targets, selected))
            require(
                existing.keys() <= targets.keys()
                and 1 <= len(existing) <= 8
                and all(
                    1 <= v <= 100 and (v == 100 or targets[k].attrs.get("dimmable"))
                    for k, v in existing.items()
                ),
                "saved_lights_changed",
            )
            info = details(targets, existing)
            if action == "preview":
                return dict(status="ok", preview=True, **info)
            before = stamp(house, targets)
            end = dict(action="end", source="current")
            if action == "end":
                probe = await viewing.session(turn, end, held=held, probe=True)
                require(probe.get("status") == "ok", probe.get("status", "unavailable"))
                source = probe.get("_observed")
                require(source in ("off", *held[1].inputs), "changed")
                verify(turn, held)
                require(
                    stamp(house, lights.points(house)[1]) == before, "manual_change"
                )
            # Apply increases only. Preserve a brighter state, never touch unselected lamps.
            wanted = {k: max(v, lights.level(targets[k])) for k, v in existing.items()}
            reserve = SHUTDOWN if action == "end" and source != "off" else 0
            remaining = deadline - clock() - reserve
            require(remaining >= MIN_LIGHT, "expired")
            try:
                async with asyncio.timeout(remaining):
                    result = await lights.illuminate(
                        turn, step, targets, wanted, remote=True
                    )
            except TimeoutError:
                return dict(
                    status="unconfirmed", stage="lights", shutdown_requested=False
                )
            if result.get("status") != "ok":
                return dict(
                    status="unconfirmed", stage="lights", shutdown_requested=False
                )
            try:
                verify(turn, held)
                _, current = lights.points(house)
                require(
                    all(
                        k in current and lights.level(current[k]) >= max(1, v - 1)
                        for k, v in wanted.items()
                    ),
                    "manual_change",
                )
                if action == "light":
                    return dict(status="ok", path_lit=True, **info)
                if source == "off":
                    return dict(status="ok", path_lit=True, already=True, **info)
                # Keep checking the exact lamps during the final source and playback checks.
                import copy

                guarded = copy.copy(turn)

                def check():
                    verify(turn, held)
                    _, fresh = lights.points(house)
                    require(
                        all(
                            k in fresh and lights.level(fresh[k]) >= max(1, v - 1)
                            for k, v in wanted.items()
                        ),
                        "manual_change",
                    )

                guarded.check = check
                if deadline - clock() < SHUTDOWN:
                    return dict(
                        status="partial",
                        stage="shutdown",
                        path_lit=True,
                        shutdown_requested=False,
                        reason="expired",
                    )
                reply = await viewing.session(guarded, end, held=held, expected=source)
            except Refusal as exc:
                return dict(
                    status="partial",
                    stage="shutdown",
                    reason=exc.data["status"],
                    lighting_checked=True,
                )
            ok = reply.get("status") == "sent"
            data = dict(status="sent" if ok else "partial", stage="shutdown", **info)
            if not ok:
                data["reason"] = reply.get("status", "unconfirmed")
            try:
                check()
                data["path_lit"] = True
            except Refusal:
                data["status"] = "partial"
                data["reason"] = "path_changed"
            if ok:
                data["shutdown_requested"] = True
            return data
