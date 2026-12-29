"""Read-only, per-request projection of the trusted reader and host clock."""

import datetime as dt
import json
import math
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Literal, TypeGuard

TOOL = {
    "type": "function",
    "name": "lookup_fact",
    "description": (
        "Read one measured room temperature or the system's local time. "
        "Use the room exactly as spoken. Never guess which room was meant."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "kind": {"type": "string", "enum": ["temperature", "local_time"]},
            "room": {"type": "string", "description": "Only for temperature."},
        },
        "required": ["kind"],
        "additionalProperties": False,
    },
}

Status = Literal[
    "ok", "missing", "ambiguous", "invalid", "stale", "disconnected", "unsupported"
]


@dataclass(frozen=True, slots=True)
class Fact:
    status: Status
    value: float | str | None = None
    source: str | None = None
    observed_at: float | None = None
    units: str | None = None


def _canonical(name: str) -> str:
    return " ".join(name.casefold().replace("-", " ").split())


def _number(value: object) -> TypeGuard[float | int]:
    return type(value) is int or (type(value) is float and math.isfinite(value))


def _temperature(record: object, now: float) -> Fact:
    if not isinstance(record, dict):
        return Fact("invalid")
    source = record.get("source", "room_reader")
    stamp = record.get("t")
    units = record.get("units", "F")
    if (
        not isinstance(source, str)
        or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,48}", source)
        or units != "F"
        or not _number(stamp)
        or stamp < 0
    ):
        return Fact("invalid")
    value = record.get("v")
    connected = record.get("connected", True)
    status: Status
    if connected is False or ("v" in record and value is None):
        status = "disconnected"
    elif (
        connected is not True
        or not _number(value)
        or not 1 <= value <= 125
        or stamp > now
    ):
        status = "invalid"
    elif now - stamp >= 600:
        status = "stale"
    else:
        status = "ok"
    return Fact(status, value if status == "ok" else None, source, stamp, units)


def lookup_fact(
    rooms: Mapping[str, object], args: object, *, now: float | None = None
) -> Fact:
    """The local reader defines the room allowlist. Never return candidate lists."""
    if not isinstance(args, dict):
        return Fact("unsupported")
    if now is None:
        now = time.time()
    if args == {"kind": "local_time"}:
        local = dt.datetime.fromtimestamp(now, tz=dt.UTC).astimezone()
        return Fact(
            "ok", local.isoformat(timespec="seconds"), "system_clock", now, "ISO8601"
        )
    if args.get("kind") != "temperature" or args.keys() - {"kind", "room"}:
        return Fact("unsupported")
    name = args.get("room", "")
    if not isinstance(name, str) or len(name) > 96:
        return Fact("unsupported")
    key = _canonical(name)
    if not key:
        return Fact("ambiguous")
    matches = [record for label, record in rooms.items() if _canonical(label) == key]
    if not matches:
        return Fact("missing")
    if len(matches) != 1:
        return Fact("ambiguous")
    return _temperature(matches[0], now)


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("ambiguous arguments")
    return result


def spoken_clock(now: float | None = None) -> str:
    """Give a voice model just the local hour and minute, in spoken English."""
    clock = dt.datetime.fromtimestamp(time.time() if now is None else now)
    small = (
        "zero one two three four five six seven eight nine ten eleven twelve "
        "thirteen fourteen fifteen sixteen seventeen eighteen nineteen"
    ).split()
    if (clock.hour, clock.minute) == (0, 0):
        return "midnight"
    if (clock.hour, clock.minute) == (12, 0):
        return "noon"
    hour = small[clock.hour % 12 or 12]
    m = clock.minute
    if m == 0:
        return hour + " o'clock"
    if m < 20:
        return hour + (" oh " if m < 10 else " ") + small[m]
    tens = ("twenty", "thirty", "forty", "fifty")[m // 10 - 2]
    return hour + " " + tens + ("-" + small[m % 10] if m % 10 else "")


def function_outputs(
    rooms: Mapping[str, object], calls: Sequence[Mapping[str, object]]
) -> list[dict[str, str]]:
    """Respond to one bounded batch of completed calls from response.done."""
    if len(calls) > 4:
        raise ValueError("too many lookups")
    results = {}
    for call in calls:
        tag = call.get("call_id")
        if (
            not isinstance(tag, str)
            or not 0 < len(tag) <= 128
            or tag in results
            or call.get("status") != "completed"
        ):
            raise ValueError("invalid call")
        payload = call.get("arguments")
        args = None
        if (
            call.get("name") == TOOL["name"]
            and isinstance(payload, str)
            and len(payload) <= 512
        ):
            try:
                args = json.loads(payload, object_pairs_hook=_unique_keys)
            except ValueError:
                pass
        fact = lookup_fact(rooms, args)
        if args == {"kind": "local_time"}:
            # The internal record retains precision. Never read its metadata aloud.
            payload = {"status": "ok", "value": spoken_clock(fact.observed_at)}
        else:
            payload = asdict(fact)
        results[tag] = {
            "type": "function_call_output",
            "call_id": tag,
            "output": json.dumps(payload, allow_nan=False),
        }
    return list(results.values())
