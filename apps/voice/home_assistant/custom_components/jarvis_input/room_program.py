"""One short-lived capability per paired turn. Never evaluate model-supplied code."""

from __future__ import annotations

import asyncio
import copy
import time
from dataclasses import dataclass, replace

from . import television, viewing
from .home_actions import confirmed
from .home_model import Refusal, canonical_room, normalize, string

ACTIONS = {
    "light": ("on", "off", "set"),
    "fan": ("on", "off", "set"),
    "shade": ("open", "close", "set"),
}
PREDICATES = {
    "playing": ("playback", "playing"),
    "paused": ("playback", "paused"),
    "lights_on": ("lights", "on"),
    "lights_off": ("lights", "off"),
}


def require(test, reason="invalid"):
    if not test:
        raise Refusal(reason)


@dataclass
class Plan:
    steps: list
    origin: tuple
    keys: frozenset
    groups: dict
    transport: object
    display: tuple | None
    facts: dict
    deadline: float

    def selected(self):
        selected = []
        for i, s in enumerate(self.steps):
            pred = s.get("when", "always")
            if pred != "always":
                key, value = PREDICATES[pred]
                require(key in self.facts, "unavailable")
                if self.facts[key] != value:
                    continue
            selected.append(i)
        return selected

    def fingerprint(self):
        return (
            self.origin,
            self.keys,
            self.transport,
            self.display,
            self.facts,
            [(i, g.fingerprint()) for i, g in self.groups.items()],
        )


def verify_caller(turn):
    turn.check()
    house = turn.house
    house.verify()
    policy = house.policy
    require(
        house.here
        and turn.origin
        == (policy.get("device_id"), policy.get("satellite_id"), house.here)
        and policy.get("follow_device_area") is True
        and policy.get("playback") is True
        and policy.get("native_assist") is True,
        "blocked",
    )


def prepare(turn, steps):
    verify_caller(turn)
    house = turn.house
    require(type(steps) is list and 1 <= len(steps) <= 6)
    local = {}
    tv = display = None
    keys = set()
    conditions = set()
    for i, s in enumerate(steps):
        require(
            type(s) is dict
            and type(s.get("kind")) is str
            and type(s.get("action")) is str
        )
        pred = s.get("when", "always")
        require(type(pred) is str and (pred == "always" or pred in PREDICATES))
        if pred != "always":
            conditions.add(PREDICATES[pred][0])
        kind = s["kind"]
        args = {k: v for k, v in s.items() if k not in ("kind", "when")}
        if kind in ACTIONS:
            require(
                args.keys() <= {"action", "name", "room", "value"}
                and args["action"] in ACTIONS[kind]
            )
            require(
                string(args.get("room"))
                and canonical_room(args["room"], house.here, house.aliases) != "all",
                "separate_request",
            )
            require("name" not in args or string(args["name"]))
            require(
                (args["action"] == "set") == ("value" in args)
                and ("value" not in args or type(args["value"]) is int)
            )
            require(
                kind != "light" or house.policy.get("lights") is True, "not_enabled"
            )
            local[i] = dict(args, kind=kind)
        elif kind == "television":
            require(not tv and not display, "overlap")
            tv = television.prepare_transport(house, args)
            require(
                not turn.observed_tv.get(tv.room)
                or turn.observed_tv[tv.room] == tv.app,
                "changed",
            )
            keys.update(tv.keys)
        elif kind == "viewing":
            require(
                not tv and not display and i == len(steps) - 1 and not conditions,
                "separate_request",
            )
            require(
                set(args) == {"action", "source"} and args["action"] in ("start", "end")
            )
            require(string(args["source"]))
            display = viewing.resources(turn)
            keys.update(display[0])
        else:
            raise Refusal("separate_request")
    groups = house.prepare(list(local.values())) if local else []
    require(len(groups) == len(local), "overlap")
    require(
        all(not (g.review or g.fixed or g.partner) for g in groups), "separate_request"
    )
    require(all(p.identity for g in groups for p in g.targets), "unavailable")
    pinned = {p.eid for g in groups for p in g.targets}
    require(not keys.intersection(pinned), "overlap")
    require(len(pinned) + int(bool(tv or display)) <= 24, "separate_request")
    keys.update(pinned)
    if groups:
        house.compile(groups)
    facts = {}
    if "lights" in conditions:
        # A guard describes the speaking room, independent of the action targets.
        require(house.policy.get("lights") is True, "not_enabled")
        lights = [
            p
            for p in house.points()
            if p.kind == "light" and normalize(p.room) == normalize(house.here)
        ]
        require(
            lights and all(p.identity and p.state in ("on", "off") for p in lights),
            "unavailable",
        )
        keys.update(p.eid for p in lights)
        facts["lights"] = "on" if any(p.state == "on" for p in lights) else "off"
    if "playback" in conditions:
        room, player, remote = television.resolve(
            house, {"room": "here", "action": "status"}
        )
        require(normalize(room) == normalize(house.here), "unavailable")
        keys.update((player, remote))
        state = viewing.playback_state(house, player)
        require(state in ("playing", "paused", "idle", "off"), "unavailable")
        facts["playback"] = state
    return Plan(
        copy.deepcopy(steps),
        turn.origin,
        frozenset(keys),
        dict(zip(local, groups, strict=True)),
        tv,
        display,
        facts,
        time.monotonic() + 4,
    )


def observe(turn, args):
    require(set(args) == {"steps"})
    plan = prepare(turn, args["steps"])
    with turn.house.reserve(plan.keys):
        verify_caller(turn)
        turn.room_plan = plan
        return {"status": "prepared", "facts": plan.facts.copy()}


def receipt(step, result):
    allowed = (
        "status",
        "targets",
        "confirmed",
        "already",
        "reason",
        "dispatched",
        "verified_playback",
        "service_off",
        "projector_off",
        "stow_signals",
        "receiver_off",
        "tv_off",
        "playback",
        "source",
        "player_wake",
        "selected",
    )
    return dict(
        kind=step["kind"],
        action=step["action"],
        **{k: result[k] for k in allowed if k in result},
    )


def matches(turn, plan):
    candidate = prepare(turn, plan.steps)
    require(candidate.fingerprint() == plan.fingerprint(), "changed")


async def run(turn, plan, args):
    require(plan is not None and time.monotonic() <= plan.deadline, "expired")
    indices = args.get("indices")
    require(
        set(args) == {"indices"}
        and type(indices) is list
        and indices
        and all(type(i) is int for i in indices)
    )
    require(indices == plan.selected(), "changed")
    house = turn.house
    rows = [
        receipt(
            s,
            {
                "status": "not_executed" if i in indices else "skipped",
                "dispatched": False,
            },
        )
        for i, s in enumerate(plan.steps)
    ]
    with house.reserve(plan.keys):
        matches(turn, plan)
        expected = None
        av = None
        if plan.display:
            last = plan.steps[-1]
            av = {"action": last["action"], "source": last["source"]}
            probe = await viewing.session(turn, av, held=plan.display, probe=True)
            require(probe.get("status") == "ok", probe.get("status", "unavailable"))
            require("_observed" in probe, "unavailable")
            expected = probe["_observed"]
            matches(turn, plan)
        require(time.monotonic() <= plan.deadline, "expired")
        cutoff = time.monotonic() + 7.4
        for i in indices:
            step = plan.steps[i]
            try:
                verify_caller(turn)
                require(turn.origin == plan.origin, "changed")
                left = cutoff - time.monotonic()
                require(left > 0.4, "expired")
                if step["kind"] == "viewing":
                    require(viewing.resources(turn) == plan.display, "changed")
                    require(left >= 5.7, "expired")
                async with asyncio.timeout(
                    min(left, 5.85 if step["kind"] == "viewing" else 2.4)
                ):
                    result = await dispatch(turn, plan, i, av, expected)
            except Refusal as exc:
                result = exc.data
            except Exception:
                result = {"status": "unconfirmed"}
            rows[i] = receipt(step, result)
            if result.get("status") != "ok":
                break
        statuses = {x["status"] for x in rows}
        status = "partial"
        if statuses <= {"ok", "skipped"}:
            status = "ok"
        elif statuses <= {"ok", "sent", "skipped"}:
            status = "sent"
        return {"status": status, "steps": rows}


async def dispatch(turn, plan, index, av, expected):
    step = plan.steps[index]
    house = turn.house
    if step["kind"] == "viewing":
        return await viewing.session(turn, av, held=plan.display, expected=expected)
    if step["kind"] == "television":
        tv = plan.transport
        result = await tv.run(house, turn.assist.context.context, turn.check)
        if result.get("status") == "ok":
            result["verified_playback"] = television.transport_command(tv.action)[1]
            if tv.action == "resume" and tv.room == house.here:
                turn.video_started = True
        return result
    # Resolve again just before this step. Pin the exact validated entities.
    old = plan.groups[index]
    request = {k: v for k, v in step.items() if k != "when"}
    (fresh,) = house.prepare([request])
    require(not fresh.review and fresh.fingerprint() == old.fingerprint(), "changed")
    commands = house.compile([fresh])
    if all(confirmed(fresh, p) for p in fresh.targets):
        return {
            "status": "ok",
            "already": True,
            "targets": len(fresh.targets),
            "confirmed": len(fresh.targets),
        }
    pinned = [replace(cmd, intent=None, slots=None) for cmd in commands]
    return await house._dispatch(turn.assist, [fresh], pinned, turn.check)
