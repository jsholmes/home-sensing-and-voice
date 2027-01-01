"""One short-lived capability per paired turn. Never evaluate model-supplied code."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import time
from dataclasses import dataclass, replace

from . import television, tv_audio, viewing
from .home_actions import confirmed
from .home_model import Refusal, binding, canonical_room, normalize, string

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
    sound: tuple | None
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
            self.sound,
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


def selection(step):
    """Resolve each target using its existing set permission. Never execute this shape."""
    plain = {k: v for k, v in step.items() if k != "when"}
    if plain.get("action") != "adjust":
        return plain
    require(set(plain) == {"action", "kind", "room", "value"} and "when" not in step)
    require(plain["kind"] in ("light", "shade") and plain["room"] == "here")
    delta = plain["value"]
    require(type(delta) is int and 2 <= abs(delta) <= 20)
    # Only for target resolution and ordinary set capability checks.
    # All executable commands must go through absolute_steps below.
    return dict(plain, action="set", value=abs(delta))


def absolute_steps(request, group):
    """Use the reserved snapshot. Refuse an incomplete group before any write."""
    if request["action"] != "adjust":
        return [group]
    require(group.kind == request["kind"] and group.action == "set")
    delta = request["value"]
    levels = {}
    for point in group.targets:
        lamp = group.kind == "light"
        if lamp and point.state == "off":
            continue
        require(point.state in (("on",) if lamp else ("open", "closed")), "unavailable")
        before = point.attrs.get("level" if lamp else "position_pct")
        require(type(before) is int and 0 <= before <= 100, "unavailable")
        level = before + delta
        require((1 if lamp else 0) <= level <= 100, "invalid_value")
        levels.setdefault(level, []).append(point)
    require(levels, "unavailable")
    return [
        replace(group, value=val, targets=tuple(points))
        for val, points in levels.items()
    ]


def prepare(turn, steps):
    verify_caller(turn)
    house = turn.house
    require(type(steps) is list and 1 <= len(steps) <= 6)
    if any(type(s) is dict and s.get("action") == "adjust" for s in steps):
        require(
            len(steps) <= 2
            and all(type(s) is dict and s.get("action") == "adjust" for s in steps)
        )
    local = {}
    tv = display = sound = None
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
        if s["action"] == "adjust":
            args = selection(s)
            args.pop("kind")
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
            tv = (
                television.prepare_app(house, args)
                if s["action"] == "open_app"
                else television.prepare_transport(house, args)
            )
            require(
                not turn.observed_tv.get(tv.room)
                or turn.observed_tv[tv.room] == tv.app,
                "changed",
            )
            keys.update(tv.keys)
        elif kind == "tv_volume":
            require(not sound and not display, "overlap")
            require(
                set(args) <= {"action", "room", "value"} and args.get("room") == "here"
            )
            require(
                args["action"] in ("movie", "up", "down", "lower_to", "raise_to", "set")
            )
            # Only the local adapter can resolve the receiver identity and route.
            route, ids = tv_audio.resources(turn, args)
            sound = (route, ids)
            keys.update((*ids, "receiver:" + route.mac))
        elif kind == "viewing":
            require(
                not tv
                and not display
                and not sound
                and i == len(steps) - 1
                and not conditions,
                "separate_request",
            )
            require(
                {"action", "source"} <= set(args) <= {"action", "source", "_from"}
                and args["action"] in ("start", "end")
                and (
                    "_from" not in args
                    or (
                        args["action"] == "start"
                        and args["_from"] in viewing.SOURCES
                        and args["_from"] != args["source"]
                    )
                )
            )
            require(string(args["source"]))
            display = viewing.resources(turn)
            keys.update(display[0])
        else:
            raise Refusal("separate_request")
    if tv and sound:
        require(tv.keys == sound[1] and tv.room == house.here, "wrong_room")
    groups = house.prepare(list(local.values())) if local else []
    require(len(groups) == len(local), "overlap")
    require(
        all(not (g.review or g.fixed or g.partner) for g in groups), "separate_request"
    )
    require(all(p.identity for g in groups for p in g.targets), "unavailable")
    pinned = {p.eid for g in groups for p in g.targets}
    require(not keys.intersection(pinned), "overlap")
    require(
        len(pinned) + int(bool(tv or display)) + int(bool(sound)) <= 24,
        "separate_request",
    )
    keys.update(pinned)
    if groups:
        house.compile(
            [
                actual
                for i, g in zip(local, groups, strict=True)
                for actual in absolute_steps(steps[i], g)
            ]
        )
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
        sound,
        display,
        facts,
        time.monotonic() + 4,
    )


def replay_binding(plan):
    """Identity of the complete ordered plan, not authority or a state snapshot."""
    if plan.display or plan.facts or not 2 <= len(plan.steps) <= 6:
        return
    origin = plan.origin
    here = origin[2]
    pins = []
    for i, step in enumerate(plan.steps):
        if (
            step.get("room", "here") not in ("here", here)
            or step.get("when", "always") != "always"
            or step.get("action") == "adjust"
        ):
            return
        if i in plan.groups:
            g = plan.groups[i]
            pin = binding([g], [selection(step)])
            if not pin or any(p.room != here for p in g.targets):
                return
            pins.append(pin)
        elif step["kind"] == "television":
            tv = plan.transport
            if tv is None or tv.room != here:
                return
            if isinstance(tv, television.AppLaunch):
                action, source = "open_app", tv.installed
            elif isinstance(tv, television.Transport):
                action, source = tv.action, tv.app
            else:
                return
            pins.append(
                television.tv_binding(
                    here, tv.device, tv.player, tv.remote, action, source
                )
            )
        elif step["kind"] == "tv_volume" and plan.sound:
            route, keys = plan.sound
            if route.room != here or step["action"] not in (
                "set",
                "lower_to",
                "raise_to",
            ):
                return
            pins.append(
                (route.room, route.device, route.mac, route.ceiling, sorted(keys))
            )
        else:
            return
    requests = [dict(selection(s), room="here") for s in plan.steps]
    payload = ("ordered_v1", origin, requests, pins)
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def observe(turn, args):
    require(set(args) in ({"steps"}, {"steps", "_expect"}))
    plan = prepare(turn, args["steps"])
    with turn.house.reserve(plan.keys):
        verify_caller(turn)
        result = {"status": "prepared", "facts": plan.facts.copy()}
        if "_expect" in args:
            pin = replay_binding(plan)
            require(pin and pin == args["_expect"], "changed")
            result["bound"] = True
        turn.room_plan = plan
        return result


def receipt(step, result):
    rows = result.get("steps")
    if step["kind"] == "shade" and isinstance(rows, list) and len(rows) == 1:
        nested = rows[0]
        if (
            isinstance(nested, dict)
            and nested.get("kind") == "shade"
            and nested.get("action") == step["action"]
            and nested.get("targets") == result.get("targets")
            and isinstance(nested.get("shade_states"), dict)
        ):
            result = dict(result, shade_states=nested["shade_states"])
    allowed = (
        "status",
        "targets",
        "confirmed",
        "already",
        "reason",
        "dispatched",
        "shade_states",
        "verified_app",
        "level",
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


# Keep the controller's entire session window (5.65s with scheduling margin).
# The six-step maximum keeps even the longest budget below link.py's 9s limit.
VIEW_WINDOW = 5.85
STEP_FLOOR = 0.4


def run_budget(count, display):
    return max(7.5, VIEW_WINDOW + count * STEP_FLOOR) if display else 7.5


def reserve_for_tail(remaining):
    """A viewing step is always last. Budget every intervening step as well."""
    return VIEW_WINDOW + (remaining - 1) * STEP_FLOOR if remaining else 0.0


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
        cutoff = time.monotonic() + run_budget(len(indices), plan.display)
        baseline = None
        if plan.sound:
            idx = next(i for i, s in enumerate(plan.steps) if s["kind"] == "tv_volume")
            if idx in indices:
                step = plan.steps[idx]
                args = {k: v for k, v in step.items() if k not in ("when", "kind")}
                baseline = await tv_audio.volume(
                    turn, args, held=plan.sound, probe=True
                )
                require(isinstance(baseline, tv_audio.State), "unavailable")
                matches(turn, plan)
        if plan.display:
            last = plan.steps[-1]
            av = {
                key: last[key] for key in ("action", "source", "_from") if key in last
            }
            probe = await viewing.session(turn, av, held=plan.display, probe=True)
            require(probe.get("status") == "ok", probe.get("status", "unavailable"))
            require("_observed" in probe, "unavailable")
            expected = probe["_observed"]
            matches(turn, plan)
        now = time.monotonic()
        require(now <= plan.deadline, "expired")
        if plan.display:
            # A slow read can consume the final step's window before any writes.
            require(cutoff - now >= reserve_for_tail(len(indices)), "expired")
        for offset, i in enumerate(indices):
            step = plan.steps[i]
            try:
                verify_caller(turn)
                require(turn.origin == plan.origin, "changed")
                left = cutoff - time.monotonic()
                if plan.display:
                    left -= reserve_for_tail(len(indices) - offset - 1)
                require(left > STEP_FLOOR, "expired")
                if step["kind"] == "viewing":
                    require(viewing.resources(turn) == plan.display, "changed")
                    require(left >= 5.7, "expired")
                async with asyncio.timeout(
                    min(
                        left,
                        VIEW_WINDOW
                        if step["kind"] == "viewing"
                        else 3.6
                        if step["kind"] == "tv_volume"
                        else 2.4,
                    )
                ):
                    result = await dispatch(turn, plan, i, av, expected, baseline)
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
        output = {"status": status, "steps": rows}
        if statuses == {"ok"}:
            pin = replay_binding(plan)
            if pin:
                output.update(_binding=pin, _area=plan.origin[2])
        return output


async def dispatch(turn, plan, index, av, expected, baseline):
    step = plan.steps[index]
    house = turn.house
    if step["kind"] == "viewing":
        return await viewing.session(turn, av, held=plan.display, expected=expected)
    if step["kind"] == "tv_volume":
        require(baseline is not None and plan.sound, "changed")
        args = {k: v for k, v in step.items() if k not in ("kind", "when")}
        return await tv_audio.volume(turn, args, held=plan.sound, baseline=baseline)
    if step["kind"] == "television":
        tv = plan.transport
        result = await tv.run(house, turn.assist.context.context, turn.check)
        if result.get("status") == "ok":
            if isinstance(tv, television.AppLaunch):
                return result
            result["verified_playback"] = television.transport_command(tv.action)[1]
            if tv.action == "resume" and tv.room == house.here:
                turn.video_started = True
        return result
    # Resolve again just before this step. Pin the exact validated entities.
    old = plan.groups[index]
    request = selection(step)
    (fresh,) = house.prepare([request])
    require(not fresh.review and fresh.fingerprint() == old.fingerprint(), "changed")
    resolved = absolute_steps(step, fresh)
    commands = house.compile(resolved)
    if all(confirmed(actual, p) for actual in resolved for p in actual.targets):
        return {
            "status": "ok",
            "already": True,
            "targets": len(fresh.targets),
            "confirmed": len(fresh.targets),
        }
    pinned = [replace(cmd, intent=None, slots=None) for cmd in commands]
    return await house._dispatch(turn.assist, resolved, pinned, turn.check)
