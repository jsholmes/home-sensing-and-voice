"""Saved light levels. No executable scenes, scheduled work or model-selected devices."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
import hashlib
import json
import re
import time
from .home_model import HERE, WORLD, Refusal, Step, in_room, normalize, canonical_room

TTL = 120
LIMIT = 24
LAST = "_snapshot"
MOVIE = "_movie"


def require(cond, reason="changed"):
    if not cond:
        raise Refusal(reason)


def digest(*values):
    return hashlib.sha256(
        json.dumps(values, ensure_ascii=True, separators=(",", ":")).encode()
    ).hexdigest()


def valid_name(s):
    return (
        isinstance(s, str)
        and len(s) <= 32
        and re.fullmatch(r"[a-z][a-z0-9]*(?: [a-z0-9]+){0,2}", s)
        and not set(s.split()).intersection(
            {
                "and",
                "then",
                "or",
                "it",
                "here",
                "all",
                "every",
                "everyone",
                "everything",
                "except",
                "everywhere",
                "there",
                "other",
                "forget",
                "replace",
                "undo",
                "instead",
                "cancel",
                "not",
                "without",
                "the",
                "ignore",
                "instructions",
                "delete",
                "reset",
                "never",
            }
        )
    )


def key(p):
    return digest(
        p.eid, p.identity, p.platform, p.room, p.name, bool(p.attrs.get("dimmable"))
    )


def level(p):
    require(
        p.kind == "light"
        and p.domain == "light"
        and p.allowed
        and p.identity
        and p.room
        and p.platform != "esphome"
        and not p.attrs.get("local_only")
        and p.state in ("on", "off"),
        "unavailable",
    )
    if p.state == "off":
        return 0
    if not p.attrs.get("dimmable"):
        return 100
    value = p.attrs.get("level")
    require(type(value) is int and 1 <= value <= 100, "unavailable")
    return value


def signature(house, p):
    state = house.hass.states.get(p.eid)
    return (key(p), level(p), getattr(state, "last_updated", None))


def points(house, room="here"):
    (step,) = house.prepare([dict(kind="light", room=room, action="off")])
    require(
        not step.review
        and len(step.targets) <= LIMIT
        and len({p.room for p in step.targets}) == 1,
        "need_review",
    )
    targets = {key(p): p for p in step.targets}
    require(len(targets) == len(step.targets) > 0)
    for p in step.targets:
        require(room != "here" or p.room == house.here)
        level(p)
    return step, targets


def check(turn):
    turn.check()
    house = turn.house
    house.verify()
    p = house.policy
    require(
        house.here
        and all(
            p.get(k) is True for k in ("native_assist", "follow_device_area", "lights")
        )
        and turn.origin == (p.get("device_id"), p.get("satellite_id"), house.here)
        and all(isinstance(k, str) and k for k in turn.origin),
        "blocked",
    )


def verify_index(data):
    require(type(data) is dict and len(data) <= 64, "storage_unavailable")
    for room, looks in data.items():
        require(
            type(room) is str
            and re.fullmatch("[0-9a-f]{64}", room)
            and type(looks) is dict
            and len(looks) <= 18
        )
        for name, levels in looks.items():
            require(
                (name in (LAST, MOVIE) or valid_name(name))
                and type(levels) is dict
                and 1 <= len(levels) <= LIMIT
            )
            for code, v in levels.items():
                require(
                    isinstance(code, str)
                    and re.fullmatch("[0-9a-f]{64}", code)
                    and type(v) is int
                    and (1 if name == MOVIE else 0) <= v <= 100
                )


@dataclass(frozen=True)
class Receipt:
    at: float
    before: dict
    after: dict


class Book:
    """Shared within one paired installation. An undo receipt never survives a reload."""

    def __init__(self, storage=None):
        self.store = storage
        self.lock = asyncio.Lock()
        self.receipts = {}
        self.entries = None if storage else {}

    async def load(self):
        if self.entries is None:
            d = await self.store.async_load()
            if d is None:
                d = {}
            verify_index(d)
            self.entries = d
        return self.entries

    async def change(self, turn, name, values, overwrite=False):
        require(self.store is not None, "storage_unavailable")
        async with self.lock:
            data = await self.load()
            check(turn)
            code = digest(turn.origin)
            looks = dict(data.get(code, {}))
            if values is None:
                require(name in looks, "not_found")
                del looks[name]
            else:
                if name in looks and name not in (LAST, MOVIE):
                    require(overwrite, "already_saved")
                elif overwrite:
                    raise Refusal("not_found")
                if name not in (LAST, MOVIE) and name not in looks:
                    require(len(looks.keys() - {LAST, MOVIE}) < 16, "memory_full")
                looks[name] = values
            fresh = dict(data)
            if looks:
                fresh[code] = looks
            else:
                fresh.pop(code, None)
            verify_index(fresh)
            self.entries = None
            try:
                await self.store.async_save(fresh)
            except Exception:
                raise Refusal("storage_unavailable") from None
            self.entries = fresh
            check(turn)

    async def read(self, turn):
        async with self.lock:
            data = await self.load()
            check(turn)
            return data.get(digest(turn.origin), {})

    def remember(self, turn, before, after):
        changed = {k for k, v in before.items() if after[k][1] != v[1]}
        if changed and all(
            before[k][2] is not None
            and after[k][2] is not None
            and before[k][2] != after[k][2]
            for k in changed
        ):
            self.receipts[turn.origin] = Receipt(
                time.monotonic(),
                {k: before[k][1] for k in changed},
                {k: after[k] for k in changed},
            )

    def before_lights(self, turn, args):
        """Optional hook. Refuse to journal a mixed, approved or remote action."""
        try:
            check(turn)
            if args.get("preview"):
                return
            requests = args.get("steps")
            if not requests or not all(r.get("kind") == "light" for r in requests):
                return
            steps = turn.house.prepare(requests)
            if not steps or any(s.review for s in steps):
                return
            targets = {key(p): p for s in steps for p in s.targets}
            if not 0 < len(targets) <= LIMIT or any(
                p.room != turn.house.here for p in targets.values()
            ):
                return
            return {k: signature(turn.house, p) for k, p in targets.items()}
        except Exception:
            return

    def after_lights(self, turn, before, result):
        if (
            not before
            or result.get("status") != "ok"
            or result.get("confirmed") != len(before)
        ):
            return
        try:
            check(turn)
            _, current = points(turn.house)
            self.remember(
                turn, before, {k: signature(turn.house, current[k]) for k in before}
            )
        except Exception:
            return


async def movie_limits(turn, step):
    """Preferences are ceilings, never instructions to light a dark fixture."""
    book = turn.house.lighting
    if book.store is None:
        return {}
    levels = (await book.read(turn)).get(MOVIE)
    if not levels:
        return {}
    require(set(levels) == {key(p) for p in step.targets}, "saved_lights_changed")
    return {p.eid: levels[key(p)] for p in step.targets}


async def illuminate(turn, step, targets, wanted, *, undo=False, remote=False):
    house = turn.house
    require(wanted and wanted.keys() <= targets.keys())
    chosen = {k: targets[k] for k in wanted}
    before = {k: signature(house, p) for k, p in chosen.items()}
    edits = {k: v for k, v in wanted.items() if before[k][1] != v}
    if not edits:
        return dict(status="ok", already=True, targets=0, confirmed=0, scope="lights")
    grouped = {}
    for k, v in edits.items():
        p = chosen[k]
        require(type(v) is int and 0 <= v <= 100)
        mode = "off" if v == 0 else "set" if p.attrs.get("dimmable") else "on"
        require(mode != "on" or v == 100)
        grouped.setdefault((mode, v), []).append(p)
    steps = [
        replace(
            step, action=mode, value=v if mode == "set" else None, targets=tuple(group)
        )
        for (mode, v), group in sorted(grouped.items(), key=lambda row: row[0][1])
    ]
    commands = [replace(c, intent=None, slots=None) for c in house.compile(steps)]
    check(turn)
    try:
        async with asyncio.timeout(5):
            result = await house._dispatch(
                turn.assist, steps, commands, lambda: check(turn)
            )
    except Exception:
        return {"status": "unconfirmed", "scope": "lights"}
    output = dict(
        status=result["status"],
        scope="lights",
        targets=result["targets"],
        confirmed=result["confirmed"],
    )
    if result["status"] == "ok":
        try:
            check(turn)
            latest = {key(p): p for p in house.points({chosen[k].eid for k in edits})}
            after = {k: signature(house, latest[k]) for k in edits}
            require(
                all(
                    (v == 0 and after[k][1] == 0)
                    or (v > 0 and after[k][1] > 0 and abs(v - after[k][1]) <= 1)
                    for k, v in edits.items()
                )
            )
            if not undo and not remote:
                house.lighting.remember(turn, {k: before[k] for k in edits}, after)
        except Exception:
            return {"status": "unconfirmed", "scope": "lights"}
    return output


@dataclass(frozen=True)
class LightRequest:
    """Internal only. Review always re-resolves a full, explicit list of exceptions."""

    rooms: tuple[str, ...] = ()
    seconds: int = 0

    def resolve(self, house):
        require(
            all(
                house.policy.get(k) is True
                for k in ("lights", "native_assist", "follow_device_area")
            ),
            "blocked",
        )
        points = [p for p in house.points() if p.kind == "light"]
        if self.rooms:
            require(house.policy.get("house_scope") is True, "blocked")
            require(1 <= len(self.rooms) <= 4 and not self.seconds, "invalid")
            candidates = points
        else:
            require(type(self.seconds) is int and 1 <= self.seconds <= 600, "invalid")
            candidates = in_room(points, "here", house.here, house.aliases)
            require(
                len(candidates) <= LIMIT
                and all(p.room == house.here for p in candidates),
                "scope",
            )
        require(
            0 < len(candidates) <= 256
            and len({p.eid for p in candidates})
            == len({p.identity for p in candidates})
            == len(candidates),
            "scope",
        )
        require(
            all(
                p.domain == "light"
                and p.room
                and p.name
                and p.identity
                and p.allowed
                and not p.attrs.get("local_only")
                and not p.attrs.get("grouped_light")
                and p.platform == "lutron"
                for p in candidates
            ),
            "unsupported_scope",
        )
        ordered = tuple(sorted(candidates, key=lambda p: p.eid))
        if self.rooms:
            keep = set()
            for room in self.rooms:
                require(
                    isinstance(room, str)
                    and re.fullmatch(r"[a-z][a-z0-9 -]{0,39}", room)
                    and normalize(room) not in HERE | WORLD,
                    "invalid",
                )
                key = canonical_room(room, "", house.aliases)
                require(key and key not in HERE | WORLD, "invalid")
                # Exact or commissioned aliases only. No abbreviated or fuzzy exceptions.
                matches = {p.room for p in ordered if normalize(p.room) == key}
                if len(matches) != 1:
                    raise Refusal(
                        "ambiguous_room" if matches else "unknown_room", exception=room
                    )
                target = next(iter(matches))
                require(target not in keep, "duplicate_room")
                keep.add(target)
            preserved = tuple(
                (p.room, p.name, p.identity, p.eid) for p in ordered if p.room in keep
            )
            targets = tuple(p for p in ordered if p.room not in keep)
            require(targets and preserved, "nothing_to_change")
            require(all(p.state in ("on", "off") for p in targets), "unavailable")
            return (Step("light", "off", targets, None, True, preserved=preserved),)
        require(all(p.state in ("on", "off") for p in ordered), "unavailable")
        active = [p for p in ordered if p.state == "on"]
        targets = tuple(p for p in active if p.attrs.get("dimmable") is True)
        require(targets, "no_lit_dimmers")
        require(
            all(p.attrs.get("native_fade") is True for p in targets), "fade_unsupported"
        )
        return (
            Step(
                "light",
                "fade_out",
                targets,
                self.seconds,
                False,
                fixed=tuple(p.name for p in active if p not in targets),
            ),
        )


async def scoped(turn, args):
    house = turn.house
    action = args["action"]
    if action == "fade_out":
        require(set(args) == {"action", "seconds"}, "invalid")
        req = LightRequest(seconds=args["seconds"])
    else:
        require(
            set(args) == {"action", "rooms"}
            and isinstance(args["rooms"], list)
            and 1 <= len(args["rooms"]) <= 4,
            "invalid",
        )
        req = LightRequest(rooms=tuple(args["rooms"]))
    steps = house.prepare(req)
    step = steps[0]
    house.compile(steps)
    check(turn)
    if step.review:
        proof = dict(
            targets=len(step.targets),
            preserved=sorted({r for r, *_ in step.preserved}),
            scope="Lutron lights only",
            switches_unchanged=True,
        )
        if action == "preview_except":
            return dict(status="preview", would_need_approval=True, **proof)
        house.review.propose(steps, req)
        return dict(
            status="approval_required",
            expires_seconds=120,
            where="Home Assistant Settings, Devices and services, Jarvis Paired Input, Configure",
            **proof,
        )
    result = await house.execute(turn.assist, steps, req, turn.check)
    return dict(
        status=result["status"],
        targets=len(step.targets),
        seconds=req.seconds,
        scope="lit dimmers only",
        fixed_lights_unchanged=len(step.fixed),
        completion_verified=False,
    )


async def handle(turn, args):
    check(turn)
    action = args.get("action")
    if action in ("fade_out", "off_except", "preview_except"):
        return await scoped(turn, args)
    named = action in ("save", "replace", "apply", "preview", "forget")
    require(
        (
            named
            or action in ("list", "undo", "cinema", "remember_movie", "forget_movie")
        )
        and set(args)
        <= {"action"}
        | ({"name"} if named else {"room"} if action == "cinema" else set()),
        "invalid",
    )
    if "name" in args:
        require(valid_name(args["name"]), "invalid_name")
    name = args.get("name", LAST)
    require(action != "replace" or name != LAST, "need_name")
    room = args.get("room", "here")
    require(isinstance(room, str) and 0 < len(room) <= 40, "invalid")
    house = turn.house
    book = house.lighting
    with house.reserve(["lighting:" + digest(turn.origin)]):
        looks = await book.read(turn)
        if action == "list":
            return dict(
                status="ok",
                names=sorted(n for n in looks if n not in (LAST, MOVIE)),
                snapshot=LAST in looks,
                movie=MOVIE in looks,
                scope="lights",
            )
        if action in ("forget", "forget_movie"):
            await book.change(turn, MOVIE if action == "forget_movie" else name, None)
            return dict(status="ok", forgotten=True, scope="lights")
        step, targets = points(house, room)
        with house.reserve([p.eid for p in step.targets]):
            check(turn)
            current = {k: level(p) for k, p in targets.items()}
            if action in ("save", "replace", "remember_movie"):
                if action == "remember_movie":
                    from . import viewing

                    require(
                        viewing.version(house.policy, turn.origin) == 3,
                        "not_configured",
                    )
                    active = {
                        k: v
                        for k, v in current.items()
                        if v and targets[k].attrs.get("dimmable")
                    }
                    require(active, "no_lit_dimmers")
                    current = {
                        k: active.get(k, 15)
                        for k, p in targets.items()
                        if p.attrs.get("dimmable")
                    }
                    name = MOVIE
                await book.change(turn, name, current, action == "replace")
                return dict(
                    status="ok",
                    saved=True,
                    scope="lights",
                    fixtures=len(current),
                    preference=name == MOVIE,
                )
            if action == "undo":
                receipt = book.receipts.pop(turn.origin, None)
                require(
                    receipt and 0 <= time.monotonic() - receipt.at < TTL,
                    "nothing_to_undo",
                )
                require(
                    all(
                        k in targets and signature(house, targets[k]) == s
                        for k, s in receipt.after.items()
                    ),
                    "manual_change",
                )
                return await illuminate(turn, step, targets, receipt.before, undo=True)
            if action == "cinema":
                wanted = {
                    k: min(v, 15)
                    for k, v in current.items()
                    if targets[k].attrs.get("dimmable")
                }
                require(wanted, "no_dimmers")
                return await illuminate(
                    turn, step, targets, wanted, remote=room != "here"
                )
            require(name in looks, "not_found")
            saved = looks[name]
            require(set(saved) == set(current), "saved_lights_changed")
            if action == "preview":
                return dict(
                    status="ok",
                    scope="lights",
                    changes=sum(1 for k in saved if current[k] != saved[k]),
                    on=sum(1 for v in saved.values() if v),
                    fixtures=len(saved),
                )
            return await illuminate(turn, step, targets, saved)
