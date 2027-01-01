"""Action compilation and observation. No Core dependency and no arbitrary services."""

from __future__ import annotations

from dataclasses import dataclass

from .home_model import OFFLINE, Point, Refusal, Step, number


@dataclass(frozen=True)
class Command:
    targets: tuple[Point, ...]
    service: str
    data: dict
    intent: str | None = None
    slots: dict | None = None

    @property
    def domain(self):
        return self.targets[0].domain


def compile_step(step: Step):
    # Group by actual domain, e.g. an exhaust switch and speed-controlled fan.
    groups = {}
    for p in step.targets:
        groups.setdefault(p.domain, []).append(p)
    result = []
    for domain, points in groups.items():
        targets = tuple(points)
        act = step.action
        v = step.value
        if domain == "light" and act == "fade_out":
            cmd = Command(targets, "turn_off", {"transition": v})
        elif domain in {"light", "fan", "switch"} and act in {"on", "off"}:
            cmd = Command(targets, "turn_" + act, {}, "HassTurn" + act.title())
        elif domain == "light" and act == "set":
            cmd = Command(
                targets,
                "turn_on",
                {"brightness_pct": v},
                "HassLightSet",
                {"brightness": v},
            )
        elif domain == "fan" and act == "set":
            cmd = Command(
                targets,
                "set_percentage",
                {"percentage": v},
                "HassFanSetSpeed",
                {"percentage": v},
            )
        elif domain == "cover" and step.kind == "shade":
            if act == "set":
                cmd = Command(
                    targets,
                    "set_cover_position",
                    {"position": v},
                    "HassSetPosition",
                    {"position": v},
                )
            elif act in ("open", "close", "stop"):
                cmd = Command(
                    targets,
                    act + "_cover",
                    {},
                    {
                        "open": "HassTurnOn",
                        "close": "HassTurnOff",
                        "stop": "HassStopMoving",
                    }[act],
                )
            else:
                raise Refusal("unsupported")
        elif domain == "scene" and act == "activate":
            cmd = Command(targets, "turn_on", {}, "HassTurnOn")
        elif domain == "media_player" and act == "volume":
            cmd = Command(
                targets,
                "volume_set",
                {"volume_level": v / 100},
                "HassSetVolume",
                {"volume_level": v},
            )
        elif domain == "media_player" and act in {"mute", "unmute"}:
            cmd = Command(
                targets,
                "volume_mute",
                {"is_volume_muted": act == "mute"},
                "HassMediaPlayer" + act.title(),
            )
        elif domain == "media_player" and act == "join" and step.partner:
            cmd = Command(targets, "join", {"group_members": [step.partner.eid]})
        elif domain == "media_player" and act == "separate":
            cmd = Command(targets, "unjoin", {})
        elif domain in {"climate", "water_heater"} and act == "set":
            cmd = Command(targets, "set_temperature", {"temperature": v})
        elif domain == "climate" and act in {"heat", "cool", "auto", "off"}:
            cmd = Command(targets, "set_hvac_mode", {"hvac_mode": act})
        elif domain == "water_heater" and act in {"heat", "off"}:
            cmd = Command(targets, "set_operation_mode", {"operation_mode": act})
        else:
            raise Refusal("unsupported")
        # Never use fuzzy intent matching for equipment with wider physical effects.
        if step.review:
            cmd = Command(targets, cmd.service, cmd.data)
        result.append(cmd)
    return result


def observed_shade(original, current):
    """Limit feedback to this exact bound shade at the time of readback."""
    if (
        not current
        or (
            original.eid,
            original.identity,
            original.platform,
            original.kind,
            original.room,
            original.name,
        )
        != (
            current.eid,
            current.identity,
            current.platform,
            current.kind,
            current.room,
            current.name,
        )
        or not current.allowed
    ):
        return None
    state = current.state
    if state in ("opening", "closing", "unknown", "unavailable"):
        return state
    value = current.attrs.get("position_pct")
    if state == "open":
        if number(value) and 0 <= value <= 100:
            return "open" if value == 100 else "partial" if value > 0 else "unknown"
        return "open_position_unknown"
    if state == "closed":
        if value is None or number(value) and value == 0:
            return "closed"
        return "unknown"
    return None


def confirmed(step: Step, point: Point | None):
    if not point or point.state in OFFLINE:
        return False
    a = point.attrs
    act = step.action
    if act == "fade_out":
        # A transition is dispatch-only even when a driver echoes its target.
        return False
    if step.kind == "shade":
        original = next((p for p in step.targets if p.eid == point.eid), None)
        state = observed_shade(original, point) if original else None
        if act in ("open", "close"):
            return state == ("closed" if act == "close" else "open")
        if act == "set" and step.value in (0, 100):
            return state == ("open" if step.value == 100 else "closed")
        if state not in ("open", "partial", "closed"):
            return False
    if act == "set":
        key = {
            "light": "level",
            "fan": "speed_pct",
            "shade": "position_pct",
            "pool": "target",
            "climate": "target",
        }[step.kind]
        got = a.get(key)
        return (
            (step.kind not in {"light", "fan"} or point.state == "on")
            and number(got)
            and abs(got - step.value) <= (0.1 if key == "target" else 1)
        )
    if step.kind == "scene":
        return False  # A successful tap says nothing about affected fixtures.
    if step.kind == "speaker":
        if act == "volume":
            return number(a.get("volume")) and abs(a["volume"] - step.value) <= 1
        if act in ("mute", "unmute"):
            return a.get("muted") is (act == "mute")
        if act == "join":
            return set(a.get("group", ())) == {point.eid, step.partner.eid}
        if act == "separate":
            return "group" in a and len(a["group"]) == 1
    if act == "stop":
        return False
    if point.domain == "water_heater":
        return a.get("mode") == act
    return point.state == ("closed" if act == "close" else act)


def outcome(steps, latest, sent, failed=False):
    count = seen = 0
    data = []
    for step in steps:
        done = 0
        for p in step.targets:
            if p.eid in sent and confirmed(step, latest.get(p.eid)):
                done += 1
        count += len(step.targets)
        seen += done
        entry = {
            "kind": step.kind,
            "action": step.action,
            "targets": len(step.targets),
            "confirmed": done,
            "sent": sum(p.eid in sent for p in step.targets),
        }
        if len({p.room for p in step.targets}) == 1:
            entry["room"] = step.targets[0].room
        if len(step.targets) == 1:
            entry["name"] = step.targets[0].name
        if step.kind == "shade" and len(step.targets) <= 24:
            readings = [
                observed_shade(p, latest.get(p.eid)) if p.eid in sent else None
                for p in step.targets
            ]
            if readings and all(readings):
                entry["shade_states"] = {
                    k: readings.count(k) for k in sorted(set(readings))
                }
        if step.value is not None:
            entry["value"] = step.value
        if step.fixed:
            entry["fixed_lights_unchanged"] = len(step.fixed)
        data.append(entry)
    status = (
        "ok"
        if seen == count and not failed and not any(step.fixed for step in steps)
        else ("partial" if seen else "unconfirmed" if failed else "sent")
    )
    return {"status": status, "confirmed": seen, "targets": count, "steps": data}
