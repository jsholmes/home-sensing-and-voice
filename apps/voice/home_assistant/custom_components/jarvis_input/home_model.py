"""Household vocabulary. Only these projections and requests cross the voice link."""

from __future__ import annotations

import hashlib
import json
import math
import re
import secrets
import time
from collections import Counter
from dataclasses import dataclass
from typing import Any

OFFLINE = {"unavailable", "unknown", "", "none"}
DIGITS = dict(
    zip(
        "zero one two three four five six seven eight nine ten eleven twelve".split(),
        map(str, range(13)),
    )
)
ACTIONS = {
    "light": {"on", "off", "set"},
    "fan": {"on", "off", "set"},
    "shade": {"open", "close", "stop", "set"},
    "scene": {"activate"},
    "switch": {"on", "off"},
    "speaker": {"volume", "mute", "unmute", "join", "separate"},
    "pool": {"on", "off", "heat", "set", "open", "close", "stop"},
    "climate": {"set", "off", "heat", "cool", "auto", "raise_target", "lower_target"},
}
WORLD = {
    "all",
    "everywhere",
    "all rooms",
    "whole house",
    "entire house",
    "house",
    "whole home",
}
HERE = {"here", "this room", "current room"}
LOCAL = {"light", "fan", "shade", "scene", "speaker", "switch", "climate"}
FIELDS = {"kind", "room", "name", "action", "value", "with_room"}


def clean(s, limit=80):
    return " ".join(s.split())[:limit] if isinstance(s, str) else ""


def normalize(s):
    value = clean(s, 140).casefold().replace("’", "").replace("'", "")
    parts = re.findall(r"[^\W\d_]+|\d+", value)
    return " ".join(
        DIGITS.get(x, x.lstrip("0") or "0" if x.isdigit() else x) for x in parts
    ).removeprefix("the ")


def string(value):
    return (
        isinstance(value, str)
        and 0 < len(value) <= 96
        and bool(normalize(value))
        and value.isprintable()
    )


def number(value):
    return type(value) in (int, float) and -1e12 < value < 1e12 and math.isfinite(value)


class Refusal(ValueError):
    def __init__(self, reason, **data):
        self.data = {"status": reason, **data}
        super().__init__(reason)


@dataclass(frozen=True)
class Point:
    eid: str
    kind: str
    room: str
    name: str
    state: str
    attrs: dict[str, Any]
    platform: str
    exposed: bool
    friendly: str = ""
    aliases: tuple[str, ...] = ()
    identity: str = ""
    allowed: bool = True

    @property
    def domain(self):
        return self.eid.partition(".")[0]


@dataclass(frozen=True)
class Step:
    kind: str
    action: str
    targets: tuple[Point, ...]
    value: int | float | None
    review: bool
    partner: Point | None = None
    fixed: tuple[str, ...] = ()
    preserved: tuple[tuple[str, str, str, str], ...] = ()

    def describe(self):
        names = [f"{p.room} / {p.name}" for p in self.targets]
        value = f" {self.value}" if self.value is not None else ""
        if self.partner:
            value += f" with {self.partner.room} / {self.partner.name}"
        if self.fixed:
            value += f" (leaving {len(self.fixed)} fixed lights alone)"
        if self.preserved:
            rooms = ", ".join(sorted({r for r, *_ in self.preserved}))
            return (
                f"Leave {rooms} untouched. Turn off {len(names)} other Lutron lights. Separate switches stay unchanged. Targets — "
                + ", ".join(names)
            )
        return f"{self.action} {self.kind}{value} — " + ", ".join(names)

    def fingerprint(self):
        selected = self.targets + ((self.partner,) if self.partner else ())
        return (
            self.kind,
            self.action,
            self.value,
            self.preserved,
            self.fixed,
            tuple(
                (
                    p.eid,
                    p.identity,
                    p.room,
                    p.name,
                    p.exposed,
                    p.platform,
                    p.state,
                    tuple(
                        p.attrs.get(k)
                        for k in (
                            "group",
                            "position_pct",
                            "volume",
                            "muted",
                            "target",
                            "heat",
                            "cool",
                            "level",
                            "speed_pct",
                            "location",
                            "features",
                        )
                    ),
                )
                for p in selected
            ),
        )


def canonical_room(name, here, aliases):
    raw = normalize(name)
    if raw in HERE:
        raw = normalize(here)
        if not raw or raw in WORLD | HERE:
            raise Refusal("need_room")
    if raw in WORLD:
        return "all"
    return {normalize(k): normalize(v) for k, v in aliases.items()}.get(raw, raw)


def in_room(points, room, here, aliases):
    key = canonical_room(room, here, aliases)
    if key == "all":
        return points
    names = {p.room for p in points if p.room}
    exact = {r for r in names if normalize(r) == key}
    if not exact:
        exact = {
            r
            for r in names
            if normalize(r).removesuffix(" room") == key.removesuffix(" room")
        }
    if len(exact) != 1:
        raise Refusal(
            "ambiguous_room" if exact else "unknown_room",
            available_rooms=sorted(names)[:45],
        )
    return [p for p in points if p.room in exact]


def by_name(points, name, *, multiple=False):
    if name is None:
        return points
    request = normalize(name)
    if not request:
        raise Refusal("invalid")

    def names(p):
        return {
            normalize(n)
            for n in [p.name, p.friendly, *p.aliases, f"{p.room} {p.name}"]
            if n
        }

    found = [p for p in points if request in names(p)]
    if not found:
        # A shortened name is safe only when the entire phrase is a unique suffix.
        found = [p for p in points if any(n.endswith(" " + request) for n in names(p))]
    if not found or len(found) > 1 and not multiple:
        raise Refusal(
            "ambiguous" if found else "not_found",
            choices=[f"{p.room} / {p.name}" for p in (found or points)[:14]],
        )
    return found


def make_step(points, request, here, aliases):
    if not isinstance(request, dict) or request.keys() - FIELDS:
        raise Refusal("invalid")
    if any(not string(v) for k, v in request.items() if k != "value"):
        raise Refusal("invalid")
    k = request.get("kind")
    action = request.get("action")
    if action not in ACTIONS.get(k, set()):
        raise Refusal("unsupported")
    value = request.get("value")
    delta = k == "climate" and action in ("raise_target", "lower_target")
    if delta:
        if (
            type(value) is not int
            or not 1 <= value <= 5
            or set(request) != {"kind", "action", "room", "value"}
        ):
            raise Refusal("invalid_value")
    elif action in {"set", "volume"}:
        if not number(value) or not 0 <= value <= 120:
            raise Refusal("invalid_value")
        if k not in ("climate", "pool") and (type(value) is not int or value > 100):
            raise Refusal("invalid_value")
    elif "value" in request:
        raise Refusal("invalid_value")
    room = request.get("room", "here" if k in LOCAL else "all")
    name = request.get("name")
    whole = canonical_room(room, here, aliases) == "all"
    if (k in {"pool", "scene", "switch"} and not name) or ("with_room" in request) != (
        action == "join"
    ):
        raise Refusal("need_name")
    options = [p for p in points if p.kind == k]
    if not options:
        raise Refusal("not_configured", category=k)
    targets = by_name(in_room(options, room, here, aliases), name)
    if not targets or len(targets) > 256:
        raise Refusal("scope")
    if any(not p.allowed for p in targets):
        raise Refusal("not_enabled")
    if any(p.attrs.get("local_only") for p in targets):
        raise Refusal("local_control_required")
    if k in {"scene", "switch", "pool", "speaker", "climate"} and len(targets) != 1:
        raise Refusal("need_room")
    if any(
        p.state in OFFLINE and (k != "scene" or p.state != "unknown") for p in targets
    ):
        raise Refusal(
            "unavailable", devices=[p.name for p in targets if p.state in OFFLINE][:8]
        )
    if delta:
        # Interpret a relative change under the same state/limits as an absolute
        # change. A second resolution under reservation must have the exact same
        # baseline, destination, mode, room and controller identity.
        p = targets[0]
        if (
            whole
            or p.platform != "paired_savant"
            or not p.identity
            or p.attrs.get("unit") != "°F"
        ):
            raise Refusal("unsupported")
        if p.state not in ("heat", "cool") or p.state not in p.attrs.get("modes", ()):
            raise Refusal("select_mode_first")
        prior = p.attrs.get("target")
        if (
            not number(prior)
            or not 55 <= prior <= 82
            or int(prior) != prior
            or prior != p.attrs.get(p.state)
            or not number(p.attrs.get("current_temperature"))
        ):
            raise Refusal("unavailable")
        value = int(prior) + (value if action == "raise_target" else -value)
        action = "set"
    partner = None
    fixed = ()
    review = k in {"scene", "pool", "switch"} or whole or len(targets) > 24
    if k == "light" and action == "set":
        if value == 0:
            action, value = "off", None
        else:
            fixed = tuple(p.name for p in targets if not p.attrs.get("dimmable"))
            targets = [p for p in targets if p.attrs.get("dimmable")]
            if not targets:
                raise Refusal("not_dimmable", devices=list(fixed[:10]))
    if k == "fan" and action == "set":
        if value == 0:
            action, value = "off", None
        elif any(not p.attrs.get("speed") for p in targets):
            raise Refusal("fixed_speed")
    if k == "shade":
        if any(
            p.domain != "cover"
            or p.platform == "intellicenter"
            or p.attrs.get("protected")
            for p in targets
        ):
            raise Refusal("protected")
        if action == "set" and any(not p.attrs.get("position") for p in targets):
            raise Refusal("no_position")
    if k == "pool":
        point = targets[0]
        allowed = {
            "switch": {"on", "off"},
            "water_heater": {"set", "heat", "off"},
            "cover": {"open", "close", "stop"},
        }
        if action not in allowed.get(point.domain, set()):
            raise Refusal("unsupported")
        if point.domain == "cover":
            raise Refusal("local_control_required")
    if k in ("climate", "pool") and action == "set":
        attrs = targets[0].attrs
        low, high = attrs.get("min_temp"), attrs.get("max_temp")
        if not number(low) or not number(high) or not low <= value <= high:
            raise Refusal("outside_range")
        if k == "climate" and (
            not number(attrs.get("target")) or abs(attrs["target"] - value) > 3
        ):
            review = True
    if (
        k == "climate" or k == "pool" and targets[0].domain == "water_heater"
    ) and action != "set":
        if action not in targets[0].attrs.get("modes", ()):
            raise Refusal("unsupported_mode")
        review = True
    if k == "speaker":
        speaker = targets[0]
        if speaker.platform != "sonos":
            raise Refusal("unsupported")
        if action == "join":
            peers = in_room(options, request["with_room"], here, aliases)
            if (
                len(peers) != 1
                or not peers[0].allowed
                or peers[0].eid == speaker.eid
                or peers[0].platform != "sonos"
                or peers[0].state in OFFLINE
            ):
                raise Refusal("need_room")
            partner = peers[0]
            if speaker.attrs.get("grouped") or partner.attrs.get("grouped"):
                raise Refusal("already_grouped")
        if (
            action in {"join", "separate"}
            or speaker.attrs.get("grouped")
            or (
                action == "volume"
                and value > 50
                or action == "unmute"
                and speaker.attrs.get("volume", 101) > 50
            )
        ):
            review = True
    return Step(
        k,
        action,
        tuple(sorted(targets, key=lambda p: p.eid)),
        value,
        review,
        partner,
        fixed,
    )


def binding(steps, requests=None):
    """Stable identity of an immediate, reversible room plan, never of its state.

    A learned request still needs a fresh plan, authorization, reservation, live
    fingerprint check and readback. Bind each step including names and setpoints.
    """
    if not 1 <= len(steps) <= 6 or sum(len(s.targets) for s in steps) > 24:
        return None
    unique = []
    for req in requests or []:
        if not isinstance(req, dict) or not {
            "kind",
            "action",
            "room",
        } <= req.keys() <= {"kind", "action", "room", "name", "value"}:
            return None
        if req not in unique:
            unique.append(req)
    if requests is not None and len(unique) != len(steps):
        return None
    rows = []
    for index, s in enumerate(steps):
        request = unique[index] if unique else {}
        if (
            s.review
            or s.fixed
            or s.partner
            or s.kind not in {"light", "shade", "fan", "speaker", "climate"}
            or s.action not in ACTIONS[s.kind]
            or s.action in ("stop", "join", "separate")
            or any(p.platform == "paired_savant" for p in s.targets)
            or (
                request
                and (request["action"] != s.action or request.get("value") != s.value)
            )
            or (
                "name" in request
                and (
                    len(s.targets) != 1
                    or normalize(request["name"]) != normalize(s.targets[0].name)
                )
            )
            or not s.targets
            or len({p.room for p in s.targets}) != 1
        ):
            return None
        for p in s.targets:
            if not p.identity or not p.room or not p.allowed:
                return None
            rows.append(
                (
                    s.kind,
                    s.action,
                    p.room,
                    p.eid,
                    p.identity,
                    p.name,
                    p.platform,
                    p.exposed,
                    # Keep the digest for existing group receipts unchanged.
                    *(
                        (s.value, "name" in request)
                        if s.value is not None or "name" in request
                        else ()
                    ),
                )
            )
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


def plan(points, steps, here, aliases):
    if not isinstance(steps, list) or not 1 <= len(steps) <= 6:
        raise Refusal("invalid")
    output = []
    touched = set()
    for i, request in enumerate(steps):
        step = make_step(points, request, here, aliases)
        # Repeating the identical room step once per shade is still one
        # request. Keep the overlap refusal for mixed scopes and conflicts.
        if (
            request in steps[:i]
            and not step.review
            and (
                (step.kind == "shade" and step.action in ("open", "close"))
                or (step.kind == "light" and step.action in ("on", "off"))
            )
        ):
            continue
        ids = {p.eid for p in step.targets}
        if step.partner:
            ids.add(step.partner.eid)
        if touched & ids:
            raise Refusal("overlap")
        touched.update(ids)
        output.append(step)
    if len(touched) > 24 and len(output) > 1:
        raise Refusal("split_request")
    return tuple(output)


class Review:
    """A second channel approves a fixed, expiring set of local targets once."""

    def __init__(self):
        self.pending = None

    def propose(self, steps, raw, now=None):
        stamp = time.monotonic() if now is None else now
        if self.get(stamp):
            raise Refusal("review_pending")
        code = secrets.token_hex(12)
        self.pending = (code, stamp + 120, steps, raw)
        return code

    def get(self, now=None):
        stamp = time.monotonic() if now is None else now
        if self.pending and stamp >= self.pending[1]:
            self.pending = None
        return self.pending

    def claim(self, code, now=None):
        item = self.get(now)
        if not item or item[0] != code:
            raise Refusal("expired")
        self.pending = None
        return item[2:]


READ_FIELDS = {
    "level",
    "position_pct",
    "speed_pct",
    "volume",
    "grouped",
    "muted",
    "unit",
    "temperature",
    "temperature_unit",
    "humidity",
    "current_temperature",
    "target",
    "wind_speed",
    "wind_speed_unit",
    "mode",
    "last_changed",
    "measured",
    "available",
    "dimmable",
    "speed",
    "position",
    "control",
    "local_only",
    "battery_pct",
    "role",
}


def heating_check(point):
    """Describe observations only. No relay, burner or heat-flow telemetry."""
    mode = point.state
    if mode not in ("heat", "cool", "auto", "off"):
        return "unavailable"
    if mode != "heat":
        return {"off": "off", "cool": "cooling_mode", "auto": "auto_mode"}[mode]
    current = point.attrs.get("current_temperature")
    target = point.attrs.get("target")
    if not number(current) or not number(target):
        return "unavailable"
    return "below_target" if current < target else "at_or_above_target"


def project(p, here=None):
    result = {"name": p.name, "state": p.state}
    if p.room and p.room != here:
        result["room"] = p.room
    if p.kind == "scene":
        return {
            "name": p.name,
            "room": p.room or "unassigned",
            **({"keypad": p.attrs["keypad"]} if p.attrs.get("keypad") else {}),
        }
    if p.platform == "paired_savant" and p.kind == "climate":
        result["heating_check"] = heating_check(p)
        result.update(
            {
                k: p.attrs[k]
                for k in ("programs", "heat", "cool")
                if p.attrs.get(k) is not None
            }
        )
    if p.kind == "camera":
        result["state"] = "unavailable" if p.state in OFFLINE else "available"
    if p.state not in OFFLINE:
        result.update(
            {k: v for k, v in p.attrs.items() if k in READ_FIELDS and v is not None}
        )
        if p.kind == "weather":
            for key in ("provider", "source_type", "location_scope", "area_label"):
                if key in p.attrs:
                    result[key] = p.attrs[key]
    return result


def select(points, args, here, aliases):
    topic = args.get("topic")
    room = args.get("room", "all")
    name = args.get("name")
    if not string(topic) or not string(room) or name is not None and not string(name):
        raise Refusal("invalid")
    allowed = {p.kind for p in points}
    scopes = {
        "overview": allowed,
        "rooms": allowed,
        "devices": allowed,
        "problems": allowed,
    }
    if topic not in allowed | scopes.keys():
        raise Refusal("not_configured", available=sorted(allowed))
    options = [p for p in points if p.kind in scopes.get(topic, {topic})]
    if not options:
        raise Refusal("unavailable")
    try:
        items = in_room(options, room, here, aliases)
    except Refusal as exc:
        # A local weather station often belongs to the site, with no HA area.
        # Preserve exact room matches and never redirect a named destination.
        if (
            topic != "weather"
            or exc.data["status"] != "unknown_room"
            or normalize(room) not in HERE | {"home", "outside", "outdoors"}
        ):
            raise
        items = [p for p in options if not p.room and p.allowed]
        if not items:
            raise
        if len(items) > 1 and not name:
            raise Refusal("ambiguous", choices=sorted(p.name for p in items)[:14])
    if name:
        items = by_name(items, name)
    return items


def inspect_house(points, args, here, aliases):
    if not isinstance(args, dict) or args.keys() - {"topic", "room", "name", "page"}:
        raise Refusal("invalid")
    topic = args.get("topic")
    items = select(
        [p for p in points if not p.attrs.get("history_only")], args, here, aliases
    )
    page = args.get("page", 1)
    if type(page) is not int or not 1 <= page <= 25:
        raise Refusal("invalid")
    room = canonical_room(args.get("room", "all"), here, aliases)
    broad = room == "all" and not args.get("name")
    if topic == "rooms":
        return {"status": "ok", "rooms": sorted({p.room for p in items if p.room})[:80]}
    if topic == "devices":
        result = {"status": "ok", "categories": dict(Counter(p.kind for p in items))}
        if not broad:
            result["devices"] = [{"type": p.kind, "name": p.name} for p in items][:50]
        return result
    if topic in ("overview", "problems"):
        data = {"status": "ok"}
        absent = [
            p
            for p in items
            if p.kind not in ("scene", "camera", "shopping") and p.state in OFFLINE
        ]
        problems = [
            p
            for p in items
            if (p.kind == "network" and p.state == "off")
            or (p.kind == "camera" and p.state in OFFLINE)
            or (p.attrs.get("alert") is True and p.state == "on")
        ]
        data["flags"] = [project(p) for p in problems[:15]]
        data["unknown_count"] = len(absent)
        data["unknown"] = [p.name for p in absent[:12]]
        if topic == "overview":
            for k in ["light", "occupancy", "fan", "speaker", "shade"]:
                group = [p for p in items if p.kind == k]
                if not group:
                    continue
                data[k] = {
                    "states": dict(Counter(p.state for p in group)),
                    "active_by_room": dict(
                        Counter(
                            p.room or p.name
                            for p in group
                            if p.state in ("on", "open", "playing")
                        )
                    ),
                }
            if broad:
                data["weather"] = [project(p) for p in items if p.kind == "weather"][:1]
        return data
    summary = {"status": "ok", "total": len(items)}
    if topic == "shopping":
        raise Refusal("use_shopping")
    if topic in ("light", "fan", "occupancy", "motion", "outlet", "network", "switch"):
        by_state = Counter(p.state for p in items)
        summary.update(
            on=by_state["on"],
            off=by_state["off"],
            unknown=len(items) - by_state["on"] - by_state["off"],
        )
        if broad and topic in ("light", "occupancy", "motion"):
            summary["active_by_room"] = dict(
                Counter(p.room or p.name for p in items if p.state == "on")
            )
            summary["missing_by_room"] = dict(
                Counter(p.room or p.name for p in items if p.state in OFFLINE)
            )
            if topic == "motion":
                summary["active_sensors"] = [p.name for p in items if p.state == "on"]
            return summary
        if broad and topic == "outlet":
            summary["off_outlets"] = [p.name for p in items if p.state == "off"][:30]
            summary["unknown_outlets"] = [p.name for p in items if p.state in OFFLINE][
                :12
            ]
            summary["on_outlets"] = [p.name for p in items if p.state == "on"][:50]
            return summary
    if topic == "scene" and broad:
        summary["rooms"] = dict(Counter(p.room or "unassigned" for p in items))
    if topic == "power" and broad:
        totals = [p for p in items if p.attrs.get("aggregate")]
        items = [p for p in items if p not in totals]

        def watts(p):
            try:
                v = float(p.state)
                return v if math.isfinite(v) else -1
            except (TypeError, ValueError):
                return -1

        items.sort(key=watts, reverse=True)
        summary["meter_totals"] = [project(p) for p in totals[:10]]
        summary["scope"] = (
            "Metered loads only. Totals may overlap. Do not add them together."
        )
    else:
        items = sorted(items, key=lambda p: (p.room, p.name))
    size = 24
    start = (page - 1) * size
    summary["devices"] = [
        project(
            p,
            items[0].room if len({p.room for p in items}) == 1 and not broad else None,
        )
        for p in items[start : start + size]
    ]
    if items and not broad and (topic != "weather" or items[0].room):
        summary["room"] = items[0].room
    if start + size < len(items):
        summary["more_page"] = page + 1
    return summary


def summarize_history(points, events, minutes, localize, start=None):
    """State changes, not identity, presence duration, or access to recordings."""
    summary = []
    for p in points:
        history = events.get(p.eid) or []
        if not history:
            continue
        changes = [(ts, val) for ts, val in history if start is None or ts >= start]
        data = {
            "name": p.name,
            "room": p.room,
            "last": history[-1][1],
            "changes": len(changes) if start is not None else max(0, len(history) - 1),
        }
        if p.kind in {"temperature", "power"}:
            values = []
            for ts, s in history:
                try:
                    v = float(s)
                    if math.isfinite(v):
                        values.append(v)
                except (ValueError, TypeError):
                    continue
            if values:
                data.update(low=min(values), high=max(values), unit=p.attrs.get("unit"))
        else:
            on = [t for t, v in changes if v in ("on", "open", "playing")]
            if on:
                data["last_active"] = localize(on[-1])
        if changes:
            data["last_change"] = localize(changes[-1][0])
        if any(v in OFFLINE for t, v in history):
            data["gaps"] = True
        summary.append((history[-1][0], data))
    if not summary:
        return {"status": "no_history"}
    summary.sort(key=lambda row: row[0], reverse=True)
    return {
        "status": "ok",
        "window_minutes": minutes,
        "sources": len(points),
        "reported": len(summary),
        "recent": [d for _, d in summary[:20]],
        "note": "First record may be the baseline before the window. Sensor activity cannot identify anyone.",
    }


def idle_lights(points, events, start, minutes):
    """Correlate only sensors in the same room with full, known history."""
    lights = Counter(
        p.room for p in points if p.room and p.kind == "light" and p.state == "on"
    )
    coverage = {}
    for p in points:
        if p.kind == "occupancy" and p.room in lights:
            coverage.setdefault(p.room, []).append(p)
    quiet = {}
    gaps = {}
    for room, count in lights.items():
        sensors = coverage.get(room, [])
        if any(p.state == "on" for p in sensors):
            continue
        if not sensors or any(
            p.state != "off"
            or not (rows := events.get(p.eid))
            or rows[0][0] > start
            or any(state not in ("on", "off") for _, state in rows)
            for p in sensors
        ):
            gaps[room] = count
        elif all(all(state == "off" for _, state in events[p.eid]) for p in sensors):
            quiet[room] = count
    return {
        "status": "ok",
        "minutes": minutes,
        "lights_on_with_no_activity_reported": quiet,
        "lights_on_without_full_coverage": gaps,
        "note": "On now. No recorded occupancy signal in the interval cannot prove a room is empty.",
    }
