"""Learn verified room operations. No arbitrary phrases, transcripts or model code."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import socket
import sqlite3
import stat
import struct
import statistics
import threading
import time
from contextlib import closing
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path

if __package__:
    from .diagnostics import private_root
    from .turn_storage import PrivateDatabase
else:
    from diagnostics import private_root
    from turn_storage import PrivateDatabase

MAX_AGE = 30 * 86400
KEY = r"[a-f0-9]{24}"
STAMP = r"[a-f0-9]{64}"
TURN = r"[a-f0-9]{16}"
APPS = {
    "Netflix": ("netflix",),
    "Disney+": ("disney+", "disney plus"),
    "HBO Max": ("hbo max", "hbo", "max"),
    "Prime Video": ("prime video", "amazon prime video"),
    "Hulu": ("hulu",),
    "Apple TV": ("apple tv", "tv"),
    "Peacock": ("peacock",),
    "Paramount+": ("paramount+", "paramount plus"),
    "YouTube": ("youtube", "you tube"),
}
ACTIONS = {
    "light": ("off", "on"),
    "shade": ("open", "close"),
    "tv": ("pause", "resume", *APPS),
}
HALL = r"(?:hall|hallway) (?:right )?(?:outside|outside of) (?:(?:the|our|my) )?"
CORRECTION = re.compile(
    r"(?:no[, ]+)?(?:(?:that(?:'s| was| is)|you got) (?:the )?wrong (?:room|lights?|shades?|one)"
    r"|wrong (?:room|lights?|shades?|one)|i (?:did not|didn't) (?:say|ask|mean|want) (?:that|those)"
    r"|that(?:'s| is| was) not what i (?:asked|meant|wanted)(?: for)?|you (?:turned|switched) (?:on|off) the wrong lights?)"
    r"(?:[.!?, ].*)?",
    re.I,
)


def label(value):
    return (
        isinstance(value, str)
        and re.fullmatch(r"[A-Za-z][A-Za-z0-9 '\-]{0,47}", value) is not None
        and value == value.strip()
        and value.casefold()
        not in {
            "all",
            "all rooms",
            "house",
            "home",
            "everywhere",
            "whole house",
            "whole home",
            "entire house",
            "this room",
            "unassigned",
            "here",
            "current room",
        }
        and not set(value.casefold().split())
        & {"and", "or", "except", "not", "don't", "if", "but", "without", "then"}
    )


def key(value):
    return hashlib.sha256(
        json.dumps(value, separators=(",", ":")).encode()
    ).hexdigest()[:24]


def caption(record):
    user = record.get("user", {})
    if (
        user.get("state") != "complete"
        or user.get("source") != "realtime"
        or record.get("followup_decision", "KEEP") != "KEEP"
        or (record.get("followup") and record.get("followup_decision") != "KEEP")
    ):
        return ""
    text = user.get("text")
    if not isinstance(text, str) or not text.isprintable() or len(text) > 512:
        return ""
    return " ".join(text.casefold().replace("’", "'").split())


def command(text):
    """A closed grammar, no fuzzy replay or prefix matching."""
    text = re.sub(
        r"^(?:(?:great|okay|ok|wonderful|thanks|thank you)[,.!] )?(?:(?:hey )?jarvis,? )?(?:(?:could|can|would|will) you )?(?:please,? )?",
        "",
        text,
    )
    return re.sub(r"(?:,? please)?[.!?]?$", "", text)


HOME_ACTIONS = {
    "light": {"on", "off", "set"},
    "shade": {"open", "close", "set"},
    "fan": {"on", "off", "set"},
    "speaker": {"volume", "mute", "unmute"},
    "climate": {"set"},
}
LEVEL_ACTIONS = {"set", "volume"}
AUDIO_ACTIONS = {"up", "down", "movie", "lower_to", "raise_to", "set"}
NUMBERS = (
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
)


def numeric_word(n):
    if n < 20:
        return NUMBERS[n]
    if n == 100:
        return "one hundred"
    tens = (
        "",
        "",
        "twenty",
        "thirty",
        "forty",
        "fifty",
        "sixty",
        "seventy",
        "eighty",
        "ninety",
    )[n // 10]
    return tens + (" " + NUMBERS[n % 10] if n % 10 else "")


def number_pattern(n):
    return rf"(?:{n}|{numeric_word(n).replace(' ', '[ -]')})"


@dataclass(frozen=True)
class Part:
    """One typed effect from a checked adapter receipt. No free-form commands."""

    kind: str
    action: str
    room: str
    name: str | None = None
    value: int | None = None

    def __post_init__(self):
        if not label(self.room):
            raise ValueError("Invalid room")
        if self.kind == "tv" and self.action == "open_app":
            if (
                self.value is not None
                or not isinstance(self.name, str)
                or not 1 <= len(self.name) <= 48
                or self.name != self.name.strip()
                or not self.name.isprintable()
                or re.sub("[^a-z0-9]", "", self.name.casefold()) in ("", "appstore")
            ):
                raise ValueError("Invalid app")
            return
        if self.name is not None and not label(self.name):
            raise ValueError("Invalid target")
        if self.kind == "tv_audio":
            if self.action not in AUDIO_ACTIONS or self.name is not None:
                raise ValueError("Invalid audio")
            low, high = (1, 10) if self.action in ("down", "up") else (0, 100)
            numeric = self.action != "movie"
        elif self.kind == "tv":
            if self.action not in ("pause", "resume") or self.name is not None:
                raise ValueError("Invalid transport")
            numeric = False
        else:
            if self.action not in HOME_ACTIONS.get(self.kind, ()):
                raise ValueError("Invalid operation")
            numeric = self.action in LEVEL_ACTIONS
            low, high = (
                (1 if self.kind in ("light", "fan") else 0),
                (50 if self.kind == "speaker" else 100),
            )
        if (
            numeric and (type(self.value) is not int or not low <= self.value <= high)
        ) or (not numeric and self.value is not None):
            raise ValueError("Invalid value")

    @property
    def data(self):
        return self.kind, self.action, self.room, self.name, self.value

    def step(self):
        return {k: v for k, v in vars(self).items() if v is not None}

    def program_step(self):
        # No private fields are ever generated from a transcript.
        fields = dict(self.step(), room="here")
        if self.kind == "tv":
            fields["kind"] = "television"
            if "name" in fields:
                fields["app"] = fields.pop("name")
        elif self.kind == "tv_audio":
            fields["kind"] = "tv_volume"
        return fields

    def noun(self):
        return (
            self.name
            or {
                "light": "lights",
                "shade": "shades",
                "fan": "fans",
                "climate": "thermostat",
                "speaker": "Sonos",
                "tv_audio": "TV volume",
                "tv": "TV",
            }[self.kind]
        )

    def phrase(self):
        if self.kind == "tv" and self.action == "open_app":
            return f"Open {self.name} on the {self.room} TV"
        thing = f"the {self.room} {self.noun()}"
        act = self.action
        if self.kind == "tv_audio":
            if act == "movie":
                return "Set the TV to movie volume"
            if act in ("down", "up"):
                return f"Turn the TV volume {act} by {self.value}"
            return f"{dict(set='Set', lower_to='Lower', raise_to='Raise')[act]} the TV volume to {self.value}"
        if act in ("on", "off"):
            return f"Turn {act} {thing}"
        if act in LEVEL_ACTIONS:
            unit = " degrees" if self.kind == "climate" else "%"
            return f"Set {thing}{' volume' if act == 'volume' else ''} to {self.value}{unit}"
        return f"{act.title()} {thing}"

    def accepts(self, text, origin, hall):
        # A missing target in a compound clause always means the speaking
        # room. Never infer another room from the previous clause.
        if self.kind == "tv":
            return (
                self.room == origin
                and self.action == "resume"
                and text in ("resume the show", "unpause the show", "unpause the tv")
            ) or Plan(origin, "tv", self.action, (self.room,)).matches(text)
        if self.kind in ("light", "shade") and self.name is None and self.value is None:
            return Plan(origin, self.kind, self.action, (self.room,)).matches(
                text, hall
            )
        if self.kind == "tv_audio":
            return self.audio_match(text)
        noun = re.escape(self.noun().casefold())
        if not self.name:
            noun = {
                "fan": "fans?",
                "shade": "(?:shades|blinds)",
                "speaker": "sonos(?: speakers?)?",
                "climate": "(?:temperature|thermostat)",
            }.get(self.kind, noun)
        room = re.escape(self.room.casefold())
        choices = [rf"{room} {noun}", rf"{noun} in (?:the )?{room}"]
        if self.room == origin:
            choices.append(rf"{noun}(?: here)?")
        target = r"(?:the )?(?:" + "|".join(choices) + ")"
        a = self.action
        if a in ("on", "off"):
            pattern = rf"(?:turn|switch) (?:{a} {target}|{target} {a})"
        elif a in LEVEL_ACTIONS:
            units = (
                r"(?: degrees(?: fahrenheit)?)?"
                if self.kind == "climate"
                else r"(?:%| percent)"
            )
            if a == "volume":
                target += r" volume"
                units += "?"
            verb = r"(?:set|dim)" if self.kind == "light" else "set"
            pattern = rf"{verb} {target} to {number_pattern(self.value)}{units}"
        else:
            pattern = rf"{a} {target}"
        return bool(re.fullmatch(pattern, text))

    def audio_match(self, text):
        # Never short-circuit an unspecified music-versus-TV volume request.
        if self.action == "movie":
            return text in (
                "set the tv to movie volume",
                "set movie volume",
                "set the movie volume",
                "use movie volume",
            )
        obj = r"(?:the )?(?:tv|apple tv|receiver|movie) volume"
        n = number_pattern(self.value)
        if self.action in ("up", "down"):
            a = self.action
            pattern = rf"turn (?:{obj} {a}|{a} {obj}) (?:by )?{n}(?: notches| points?| percentage points?)?"
        else:
            verb = {"set": "set", "lower_to": "lower", "raise_to": "raise"}[self.action]
            pattern = rf"{verb} {obj} to {n}(?:%| percent)?"
        return bool(re.fullmatch(pattern, text))


def match_parts(parts, text, origin, hall):
    """Match every clause exactly once, irrespective of adapter step order."""
    if len(parts) == 1:
        return parts[0].accepts(text, origin, hall)
    clauses = re.split(r",? and (?:also )?|, ", text)
    if len(parts) != len(clauses) or not all(clauses):
        return False
    remaining = list(parts)
    # A final action can govern a noun list ("turn A and B off").
    end = re.fullmatch(r"(.+) (on|off)", clauses[-1])
    if (
        end
        and re.fullmatch(r"(turn|switch) (?!on |off ).+", clauses[0])
        and not re.match(r"(?:turn|switch) ", clauses[-1])
    ):
        clauses[0] += " " + end[2]
        clauses[-1] = end[1]
    prefix = ""
    for clause in clauses:
        matches = [p for p in remaining if p.accepts(clause, origin, hall)]
        if not matches and prefix:
            matches = [p for p in remaining if p.accepts(prefix + clause, origin, hall)]
            if not matches and " in " in prefix:
                matches = [
                    p
                    for p in remaining
                    if p.accepts(
                        prefix.split(" in ")[0].split(" the ")[0] + " " + clause,
                        origin,
                        hall,
                    )
                ]
        else:
            inherited = re.match(
                r"(?:(?:turn|switch) (?:on|off)|close|open|mute|unmute) (?:(?:the )?(?:lights|shades|blinds|fans) in )?",
                clause,
            )
            prefix = inherited[0] if inherited else ""
            if not prefix and re.fullmatch(r"(turn|switch) .+ (on|off)", clause):
                prefix = "turn " + clause.split()[-1] + " "
        if len(matches) != 1:
            return False
        remaining.remove(matches[0])
    return not remaining


@dataclass(frozen=True)
class Plan:
    origin: str
    kind: str
    action: str
    rooms: tuple[str, ...]
    transport: tuple[str, str] | None = None
    commands: tuple[Part, ...] = ()

    @classmethod
    def compose(cls, origin, effects, transport=None):
        # Keep the existing stable key and wire format for older single groups.
        effects = tuple(effects)
        rooms = tuple(dict.fromkeys(s.room for s in effects))
        simple = all(
            p.kind in ("light", "shade")
            and p.value is None
            and p.name is None
            and (p.kind, p.action) == (effects[0].kind, effects[0].action)
            for p in effects
        )
        if (
            simple
            and len(rooms) == len(effects)
            and 1 <= len(rooms) <= 2
            and (len(rooms) == 1 or origin == rooms[0])
        ):
            return cls(origin, effects[0].kind, effects[0].action, rooms, transport)
        return cls(origin, "routine", "apply", rooms, transport, effects)

    @property
    def effects(self):
        return self.commands or tuple(
            Part(self.kind, self.action, r) for r in self.rooms
        )

    @property
    def kinds(self):
        return ({c.kind for c in self.commands} if self.commands else {self.kind}) | (
            {"tv"} if self.transport else set()
        )

    def __post_init__(self):
        if self.kind == "ordered":
            if not (
                label(self.origin)
                and self.action == "apply"
                and self.transport is None
                and self.rooms == (self.origin,)
                and isinstance(self.commands, tuple)
                and 2 <= len(self.commands) <= 6
                and all(
                    isinstance(p, Part)
                    and p.room == self.origin
                    and (
                        p.kind in ("light", "shade", "fan", "tv")
                        or p.kind == "tv_audio"
                        and p.action in ("set", "lower_to", "raise_to")
                    )
                    for p in self.commands
                )
                and len(set(self.commands)) == len(self.commands)
                and all(
                    sum(p.kind == k for p in self.commands) <= 1
                    for k in ("tv", "tv_audio")
                )
            ):
                raise ValueError("Invalid ordered program")
            return
        if self.commands:
            if not (
                label(self.origin)
                and self.kind == "routine"
                and self.action == "apply"
                and isinstance(self.commands, tuple)
                and 1 <= len(self.commands) <= 6
                and all(isinstance(p, Part) and p.kind != "tv" for p in self.commands)
                and len(set(self.commands)) == len(self.commands)
                and self.rooms == tuple(dict.fromkeys(p.room for p in self.commands))
                and (
                    "tv_audio" not in self.kinds
                    or (len(self.commands) == 1 and self.rooms == (self.origin,))
                )
                and (
                    self.transport is None
                    or (
                        self.kinds <= {"light", "shade", "tv"}
                        and isinstance(self.transport, tuple)
                        and len(self.transport) == 2
                        and self.transport[0] in ("pause", "resume")
                        and label(self.transport[1])
                    )
                )
            ):
                raise ValueError("Invalid compound plan")
            return
        if not (
            label(self.origin)
            and self.kind in ACTIONS
            and self.action in ACTIONS[self.kind]
            and 1 <= len(self.rooms) <= 2
            and (self.kind != "tv" or len(self.rooms) == 1)
            and (
                self.transport is None
                or (
                    self.kind in ("light", "shade")
                    and isinstance(self.transport, tuple)
                    and len(self.transport) == 2
                    and self.transport[0] in ("pause", "resume")
                    and label(self.transport[1])
                )
            )
            and all(label(r) for r in self.rooms)
            and len(set(r.casefold() for r in self.rooms)) == len(self.rooms)
            and (len(self.rooms) == 1 or self.origin == self.rooms[0])
        ):
            raise ValueError("Invalid room plan")

    @property
    def body(self):
        base = (self.origin, self.kind, self.action, self.rooms)
        if self.commands:
            return (*base, self.transport, tuple(c.data for c in self.commands))
        return (*base, self.transport) if self.transport else base

    @classmethod
    def decode(cls, raw):
        area, kind, action, rooms, *extra = json.loads(raw)
        if len(extra) == 2:
            return cls(
                area,
                kind,
                action,
                tuple(rooms),
                tuple(extra[0]) if extra[0] is not None else None,
                tuple(Part(*c) for c in extra[1]),
            )
        if len(extra) > 1:
            raise ValueError("Unexpected plan fields")
        return cls(area, kind, action, tuple(rooms), tuple(extra[0]) if extra else None)

    def parts(self):
        action, room = self.transport
        return (
            replace(self, transport=None),
            Plan(self.origin, "tv", action, (room,)),
        )

    @property
    def id(self):
        if self.kind not in ("tv", "ordered") and len(self.effects) > 1:
            # Rewording/reordering must not duplicate, reactivate or bypass a
            # paused lesson. The stored order still matches the adapter digest.
            ordered = sorted(
                self.effects,
                key=lambda c: (
                    c.room != self.origin,
                    c.room,
                    c.kind,
                    c.name or "",
                    c.action,
                    c.value or 0,
                ),
            )
            return key(Plan.compose(self.origin, ordered, self.transport).body)
        return key(self.body)

    @property
    def steps(self):
        if self.commands:
            return [s.step() for s in self.commands]
        return [
            {"room": r, "kind": self.kind, "action": self.action} for r in self.rooms
        ]

    def operation(self):
        if self.kind == "ordered":
            return "room_program", {"steps": [p.program_step() for p in self.commands]}
        if self.transport:
            return "combined_control", dict(p.operation() for p in self.parts())
        if "tv_audio" in self.kinds:
            args = self.commands[0].step()
            del args["kind"]
            return "tv_volume", args
        if self.kind != "tv":
            return "home_control", {"steps": self.steps}
        args = {"room": self.rooms[0], "action": self.action}
        if self.action in APPS:
            args.update(action="open_app", app=self.action)
        return "television", args

    def phrase(self, inverse=False):
        if self.commands:
            if inverse:
                return None
            effects = list(self.commands)
            if self.transport:
                effects.append(Part("tv", *self.transport))
            separator = " then " if self.kind == "ordered" else " and "
            return separator.join(s.phrase() for s in effects)
        if self.transport:
            device, tv = self.parts()
            second = tv.phrase(inverse)
            return device.phrase(inverse) + " and " + second[0].lower() + second[1:]
        if self.kind == "tv":
            target = "the " + self.rooms[0] + " TV"
            if self.action in APPS:
                return None if inverse else f"Open {self.action} on {target}"
            action = (
                {"pause": "resume", "resume": "pause"}[self.action]
                if inverse
                else self.action
            )
            return action.title() + " " + target
        action = self.action
        if inverse:
            action = next(a for a in ACTIONS[self.kind] if a != action)
        verb = ("Turn " + action) if self.kind == "light" else action.title()
        return f"{verb} the {self.kind}s in the " + " and the ".join(self.rooms)

    def matches(self, text, hall=None):
        """Only explicit, positive imperatives. A pronoun always goes to dialogue."""
        if self.kind == "ordered":
            return False  # Only the reviewed, in-memory link can match a program.
        v = command(text)
        if self.transport or self.commands:
            parts = self.effects + (
                (Part("tv", *self.transport),) if self.transport else ()
            )
            return match_parts(parts, v, self.origin, hall)
        if len(self.rooms) > 1 and match_parts(self.effects, v, self.origin, hall):
            return True
        if self.kind == "tv":
            room = re.escape(self.rooms[0].casefold())
            target = (
                rf"(?:the )?(?:{room} (?:apple )?tv|(?:apple )?tv in (?:the )?{room})"
            )
            if self.rooms[0] == self.origin:
                target = rf"(?:{target}|(?:the )?(?:apple )?tv(?: here)?)"
            if self.action in APPS:
                aliases = "|".join(re.escape(a) for a in APPS[self.action] if a != "tv")
                return bool(
                    re.fullmatch(rf"(?:open|launch) (?:{aliases}) on {target}", v)
                )
            return bool(re.fullmatch(rf"{self.action} {target}", v))
        names = []
        for room in self.rooms:
            explicit = rf"(?:(?:the|our|my) )?{re.escape(room.casefold())}"
            noun = "lights" if self.kind == "light" else "(?:shades|blinds)"
            options = [rf"{explicit} {noun}", rf"(?:the )?{noun} in {explicit}"]
            if room == self.origin:
                options.append(rf"(?:the )?{noun}(?: (?:here|in this room))?")
            if self.kind == "light" and room == hall and room != self.origin:
                origin = re.escape(self.origin.casefold())
                if origin.endswith("bedroom"):
                    origin = rf"(?:{origin}|bedroom)"
                options.extend(
                    [
                        rf"(?:the )?{HALL}{origin} lights",
                        rf"(?:the )?(?:(?:hallway|hall) )?lights (?:that are )?(?:right )?outside (?:of )?(?:(?:the|our|my) )?{origin}",
                        rf"(?:the )?lights in (?:the )?{HALL}{origin}",
                    ]
                )
                if len(self.rooms) == 2:
                    options.append(
                        r"(?:the )?(?:hall|hallway) lights outside (?:of )?it"
                    )
            names.append("(?:" + "|".join(options) + ")")
        nouns = r",? and (?:also )?".join(names)
        if len(names) == 2:
            first, last = (re.escape(r.casefold()) for r in self.rooms)
            nouns = rf"(?:{nouns}|(?:the )?{self.kind}s in (?:the )?{first} and (?:the )?{last})"
        if self.kind == "light":
            return bool(
                re.fullmatch(
                    rf"(?:turn|switch) (?:{self.action} {nouns}|{nouns} {self.action})",
                    v,
                )
            )
        verb = "raise" if self.action == "open" else "lower"
        return bool(
            re.fullmatch(
                rf"(?:{self.action} {nouns}(?: (?:fully|all the way))?|fully (?:{verb}|{self.action}) {nouns}|{verb} {nouns} (?:fully|all the way))",
                v,
            )
        )


@dataclass(frozen=True)
class Skill:
    plan: Plan
    stamp: str
    count: int
    hall: str | None = None
    last_duration: int | None = field(default=None, compare=False)

    @property
    def route(self):
        return (
            "reflex"
            if not self.plan.transport
            and self.plan.rooms == (self.plan.origin,)
            and len(self.plan.commands) <= 1
            else "learned"
        )


def verified_tv(call, area):
    args, result = call.get("arguments"), call.get("result")
    if (
        call.get("layer") != "adapter"
        or call.get("state") != "returned"
        or not isinstance(result, dict)
        or result.get("status") != "ok"
        or not isinstance(args, dict)
    ):
        return None
    room = result.get("_area")
    digest = result.get("_binding")
    action = args.get("action")
    request = args.get("room")
    if (
        not label(room)
        or not isinstance(request, str)
        or (
            area
            if request.casefold() in ("here", "this room", "current room")
            else request
        ).casefold()
        != room.casefold()
        or not isinstance(digest, str)
        or not re.fullmatch(STAMP, digest)
        or args.get("_expect", digest) != digest
    ):
        return None
    fields = set(args) - {"_expect"}
    if action == "open_app" and fields == {"room", "action", "app"}:
        app, source = args["app"], result.get("_source")
        if not isinstance(app, str) or not isinstance(source, str):
            return None
        action = next(
            (
                k
                for k, v in APPS.items()
                if app.casefold() in v and source.casefold() in v
            ),
            None,
        )
        if not action:
            return None
    elif action not in ("pause", "resume") or fields != {"room", "action"}:
        return None
    return Skill(Plan(area, "tv", action, (room,)), digest, 1)


def ordered_plan(area, args):
    """Lossless, room-local subset of the agent's typed program. Never parse speech."""
    if (
        not isinstance(args, dict)
        or set(args) != {"steps"}
        or type(args["steps"]) is not list
        or not 2 <= len(args["steps"]) <= 6
    ):
        return
    parts = []
    try:
        for step in args["steps"]:
            if (
                type(step) is not dict
                or step.get("room", "here") not in ("here", area)
                or step.get("when", "always") != "always"
            ):
                return
            raw = dict(step, room="here")
            raw.pop("when", None)
            kind = raw["kind"]
            item = Part(
                {"television": "tv", "tv_volume": "tv_audio"}.get(kind, kind),
                raw["action"],
                area,
                raw.get("app" if kind == "television" else "name"),
                raw.get("value"),
            )
            if raw != item.program_step():
                return
            parts.append(item)
        return Plan(area, "ordered", "apply", (area,), commands=tuple(parts))
    except (KeyError, ValueError, TypeError):
        return


def verified_program(call, area):
    """Require one complete prepare/run pair and proof for every ordered effect."""
    pair = call.get("parts")
    if (
        not isinstance(pair, list)
        or len(pair) != 2
        or not all(
            isinstance(c, dict)
            and c.get("layer") == "adapter"
            and c.get("state") == "returned"
            and c.get("name") == expected
            and type(c.get("arguments")) is dict
            and type(c.get("result")) is dict
            for c, expected in zip(pair, ("room_prepare", "room_run"))
        )
    ):
        return
    prep, run = pair
    args = prep["arguments"].copy()
    ready = prep["result"]
    done = run["result"]
    stamp = done.get("_binding")
    if (
        not isinstance(stamp, str)
        or not re.fullmatch(STAMP, stamp)
        or done.get("_area") != area
        or done.get("status") != "ok"
        or done.get("dispatched") is False
        or ready.get("status") != "prepared"
        or ready.get("facts") != {}
        or (
            "_expect" in args
            and (args.pop("_expect") != stamp or ready.get("bound") is not True)
        )
    ):
        return
    plan = ordered_plan(area, args)
    rows = done.get("steps")
    if not plan or type(rows) is not list or len(rows) != len(plan.commands):
        return
    if run["arguments"] != {"indices": list(range(len(rows)))} or not all(
        type(i) is int for i in run["arguments"]["indices"]
    ):
        return
    count = 0
    for part, row in zip(plan.commands, rows):
        if (
            type(row) is not dict
            or row.get("status") != "ok"
            or row.get("kind") != part.program_step()["kind"]
            or row.get("action") != part.action
        ):
            return
        if part.kind == "tv":
            if part.action == "open_app":
                if row.get("verified_app") is not True:
                    return
            elif (
                row.get("verified_playback")
                != {"pause": "paused", "resume": "playing"}[part.action]
            ):
                return
            count += 1
        elif part.kind == "tv_audio":
            if (
                row.get("confirmed") is not True
                or row.get("source") != "apple_tv"
                or type(row.get("level")) is not int
                or row["level"] != part.value
            ):
                return
            count += 1
        else:
            n = row.get("targets")
            if (
                type(n) is not int
                or not 1 <= n <= 24
                or type(row.get("confirmed")) is not int
                or row["confirmed"] != n
            ):
                return
            count += n
    if count <= 24:
        return Skill(plan, stamp, count)


def verified(call, area):
    """Compile parameters from the authenticated adapter receipt, never model text."""
    if not label(area):
        return None
    if call.get("name") == "room_program":
        return verified_program(call, area)
    if call.get("name") == "combined_control":
        parts = call.get("parts", {})
        if (
            call.get("layer") != "adapter"
            or call.get("state") != "returned"
            or not isinstance(parts, dict)
            or set(parts) != {"home_control", "television"}
            or not all(
                isinstance(c, dict)
                and c.get("name") == n
                and c.get("combined_plan") is True
                for n, c in parts.items()
            )
        ):
            return None
        device = verified(parts["home_control"], area)
        tv = verified_tv(parts["television"], area)
        if not (
            device
            and tv
            and device.plan.kinds <= {"light", "shade"}
            and device.count < 24
            and tv.plan.action in ("pause", "resume")
        ):
            return None
        p = device.plan
        plan = replace(p, transport=(tv.plan.action, tv.plan.rooms[0]))
        stamp = hashlib.sha256((device.stamp + "." + tv.stamp).encode()).hexdigest()
        return Skill(plan, stamp, device.count + 1)
    if call.get("name") == "television":
        return verified_tv(call, area)
    args, result = call.get("arguments"), call.get("result")
    if call.get("name") == "tv_volume":
        if (
            call.get("layer") != "adapter"
            or call.get("state") != "returned"
            or not isinstance(args, dict)
            or set(args) - {"room", "action", "value", "_expect"}
            or not isinstance(result, dict)
            or result.get("status") != "ok"
            or result.get("source") != "apple_tv"
            or result.get("unit") != "controller"
            or result.get("room") != area
            or result.get("confirmed") is not True
            or result.get("muted") is not False
            or args.get("room") not in ("here", area)
            or not isinstance(result.get("_binding"), str)
            or not re.fullmatch(STAMP, result["_binding"])
            or args.get("_expect", result["_binding"]) != result["_binding"]
        ):
            return None
        old, level = result.get("before"), result.get("level")
        action = args.get("action")
        value = args.get("value")
        if not (
            type(old) is int
            and type(level) is int
            and 0 <= old <= 100
            and 0 <= level <= 100
            and (level <= 65 or level <= old)
        ):
            return None
        try:
            piece = Part("tv_audio", action, area, None, value)
        except (ValueError, TypeError):
            return None
        if (
            (action == "down" and level != max(0, old - value))
            or (action == "up" and level != old + value)
            or (action in ("set", "lower_to", "raise_to") and value != level)
            or (action == "lower_to" and level > old)
            or (action == "raise_to" and level < old)
        ):
            return None
        return Skill(Plan.compose(area, (piece,)), result["_binding"], 1)
    if (
        call.get("layer") != "adapter"
        or call.get("name") != "home_control"
        or call.get("state") != "returned"
    ):
        return None
    return verified_control(args, result, area)


def verified_control(args, result, area):
    """Check a paired home_control receipt against the requested steps."""
    if (
        not label(area)
        or not isinstance(result, dict)
        or result.get("status") != "ok"
        or not isinstance(args, dict)
        or args.keys() - {"steps", "preview", "_expect"}
        or args.get("preview", False) is not False
    ):
        return None
    steps, receipts = args.get("steps"), result.get("steps")
    stamp = result.get("_binding")
    if (
        not isinstance(steps, list)
        or not isinstance(receipts, list)
        or not 1 <= len(receipts) <= len(steps) <= 6
        or not isinstance(stamp, str)
        or not re.fullmatch(STAMP, stamp)
        or args.get("_expect", stamp) != stamp
    ):
        return None
    unique = []
    for s in steps:
        if not isinstance(s, dict) or not {"kind", "action", "room"} <= s.keys() <= {
            "kind",
            "action",
            "room",
            "name",
            "value",
        }:
            return None
        if s not in unique:
            unique.append(s)
    if len(unique) != len(receipts):
        return None
    effects = []
    count = 0
    for s, row in zip(unique, receipts):
        if not isinstance(row, dict):
            return None
        room = row.get("room")
        n = row.get("targets")
        if (
            not label(room)
            or not isinstance(s["room"], str)
            or (
                area
                if s["room"].casefold() in ("here", "this room", "current room")
                else s["room"]
            ).casefold()
            != room.casefold()
            or any(s[k] != row.get(k) for k in ("kind", "action"))
            or ("value" in s) != ("value" in row)
            or (
                "value" in s
                and (
                    type(s["value"]) is not int
                    or type(row["value"]) is not int
                    or s["value"] != row["value"]
                )
            )
            or (
                "name" in s
                and (
                    n != 1
                    or not label(s["name"])
                    or not label(row.get("name"))
                    or s["name"].casefold() != row["name"].casefold()
                )
            )
            or type(row.get("confirmed")) is not int
            or type(row.get("sent")) is not int
            or type(n) is not int
            or n < 1
            or n != row.get("confirmed")
            or n != row.get("sent")
            or row.get("fixed_lights_unchanged")
        ):
            return None
        count += n
        try:
            if s["kind"] not in HOME_ACTIONS:
                return None
            effects.append(
                Part(
                    s["kind"],
                    s["action"],
                    room,
                    row.get("name") if "name" in s else None,
                    s.get("value"),
                )
            )
        except (ValueError, TypeError):
            return None
    if count > 24 or any(
        type(result.get(k)) is not int or result[k] != count
        for k in ("confirmed", "targets")
    ):
        return None
    try:
        return Skill(
            Plan.compose(area, effects),
            stamp,
            count,
        )
    except (ValueError, TypeError):
        return None


def program_candidate(calls):
    if len(calls) != 2 or [c.get("name") for c in calls] != [
        "room_prepare",
        "room_run",
    ]:
        return []
    return [
        dict(
            name="room_program",
            layer="adapter",
            parts=calls,
            arguments=calls[0].get("arguments"),
            result=calls[1].get("result"),
            start_ms=calls[0].get("start_ms"),
            end_ms=calls[1].get("end_ms"),
        )
    ]


def candidates(data):
    adapter = [c for c in data.get("calls", []) if c.get("layer") == "adapter"]
    if any(c.get("name") in ("room_prepare", "room_run") for c in adapter):
        return program_candidate(adapter)
    calls = [
        c
        for c in adapter
        if isinstance(c.get("arguments"), dict)
        and (
            (
                c.get("name") == "home_control"
                and c["arguments"].get("preview") is not True
            )
            or (
                c.get("name") == "television"
                and c["arguments"].get("action") in ("pause", "resume", "open_app")
            )
            or (
                c.get("name") == "tv_volume"
                and c["arguments"].get("action") != "status"
            )
        )
    ]
    if len(calls) == 2 and all(c.get("combined_plan") is True for c in calls):
        parts = {c["name"]: c for c in calls}
        if set(parts) == {"home_control", "television"}:
            matched = all(c.get("state") == "returned" for c in calls)
            states = [
                c["result"].get("status") if isinstance(c.get("result"), dict) else None
                for c in calls
            ]
            status = (
                "ok"
                if states == ["ok", "ok"]
                else "partial"
                if "ok" in states
                else "changed"
                if "changed" in states
                else "unconfirmed"
            )
            return [
                dict(
                    name="combined_control",
                    layer="adapter",
                    parts=parts,
                    arguments={n: c["arguments"] for n, c in parts.items()},
                    state="returned" if matched else "failed",
                    start_ms=calls[0].get("start_ms"),
                    end_ms=calls[-1].get("end_ms"),
                    result={"status": status},
                )
            ]
    return calls


def elapsed(data, at):
    origin = data.get("times_ms", {}).get("input_end")
    if (
        type(origin) in (float, int)
        and type(at) in (float, int)
        and 0 <= at - origin < 60000
    ):
        return round(at - origin)
    return None


def reply_cost(model, responses):
    """Estimated USD for completed Realtime answer generation only.

    Standard per-million rates checked 2026-12-30 at
    https://developers.openai.com/api/docs/pricing . Keep the provider's
    details in memory only. Never guess a missing modality or cache split.
    """
    if model != "gpt-realtime-2.1" or not responses:
        return None
    total = 0
    for response in responses:
        u = response.get("usage")
        if not isinstance(u, dict) or response.get("status") != "completed":
            return None
        incoming, outgoing = u.get("input_token_details"), u.get("output_token_details")
        if not isinstance(incoming, dict) or not isinstance(outgoing, dict):
            return None
        cached = incoming.get("cached_tokens")
        cache = incoming.get("cached_tokens_details") if cached else {}
        if not isinstance(cache, dict):
            return None

        def pair(data):
            return data.get("text_tokens", 0), data.get("audio_tokens", 0)

        ti, ai = pair(incoming)
        tc, ac = pair(cache)
        to, ao = pair(outgoing)
        if (
            any(
                type(x) is not int or not 0 <= x <= 10_000_000
                for x in (ti, ai, tc, ac, to, ao, cached)
            )
            or ti + ai != u.get("input_tokens")
            or tc + ac != cached
            or tc > ti
            or ac > ai
            or to + ao != u.get("output_tokens")
            or ti + ai + to + ao != u.get("total_tokens")
        ):
            return None
        total += (ti - tc) * 4 + (ai - ac) * 32 + cached * 0.40 + to * 24 + ao * 64
    return round(total / 1_000_000, 8)


def lesson_operation(area, items):
    """Canonical shape for the small subset independently provable from HA receipts."""
    if not label(area) or not 1 <= len(items) <= 2:
        return
    if len(items) == 1 and items[0][0] == "room_program":
        plan = ordered_plan(area, items[0][1])
        if plan:
            return json.dumps(dict([plan.operation()]), sort_keys=True, allow_nan=False)
        return
    effects = {}

    def local(step):
        return step.get("room", "here") in ("here", area)

    for name, args in items:
        if name in effects or not isinstance(args, dict):
            return
        if (
            name == "television"
            and local(args)
            and args.get("action") in ("pause", "resume", "open_app")
        ):
            effects[name] = dict(args, room=area)
        elif (
            name == "tv_volume"
            and len(items) == 1
            and local(args)
            and args.get("action") in ("lower_to", "raise_to", "set")
            and type(args.get("value")) is int
            and 0 <= args["value"] <= 100
            and args.keys() <= {"action", "room", "value"}
        ):
            effects[name] = dict(args, room=area)
        elif (
            name == "home_control"
            and args.get("preview") is not True
            and args.get("steps")
            and all(
                isinstance(step, dict)
                and step.get("kind") in ("light", "shade", "fan", "speaker", "climate")
                and local(step)
                for step in args["steps"]
            )
        ):
            effects[name] = {"steps": [dict(step, room=area) for step in args["steps"]]}
        else:
            return
    return json.dumps(effects, sort_keys=True, allow_nan=False)


@dataclass(frozen=True)
class Lesson:
    """Ephemeral evidence. A transcript or a saved tool log cannot create this."""

    turn: str
    area: str
    spoken: str
    operation: str

    @classmethod
    def from_check(cls, data, area, items):
        words = caption(data)
        turn = data.get("id")
        if (
            not words
            or data.get("followup")
            or area != data.get("voice_area")
            or not isinstance(turn, str)
            or not re.fullmatch(TURN, turn)
        ):
            return
        operation = lesson_operation(area, items)
        if operation:
            return cls(turn, area, key([area, words]), operation)

    def proves(self, data, skill):
        name, args = skill.plan.operation()
        items = list(args.items()) if name == "combined_control" else [(name, args)]
        return self == Lesson.from_check(data, skill.plan.origin, items)


class Learning(PrivateDatabase):
    filename = "room-skills.sqlite3"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._links = {}
        self._lock = threading.Lock()

    def _link(self, lesson, skill):
        # Keep only a fingerprint with the exact independently verified binding.
        with self._lock:
            if lesson.spoken in self._links:
                old = self._links[lesson.spoken]
                if old is None or (old.plan, old.hall) != (skill.plan, skill.hall):
                    # Divergent meanings stay blocked even after another success.
                    self._links[lesson.spoken] = None
                    return
                # Only observe() after a new independent proof AND complete
                # delivery can replace a stale binding for the very same plan.
            elif len(self._links) >= 256:
                self._links.pop(next(iter(self._links)))
            self._links[lesson.spoken] = skill

    def _drop(self, sid):
        with self._lock:
            for token, skill in list(self._links.items()):
                if skill and skill.plan.id == sid:
                    del self._links[token]

    def resolve(self, area, text, options, *, semantic=False):
        if not text:
            return
        if semantic:
            with self._lock:
                token = key([area, text])
                learned = self._links.get(token)
                if learned is None and token in self._links:
                    return None
            if learned is not None:
                for candidate in options:
                    if (candidate.plan, candidate.stamp, candidate.count) == (
                        learned.plan,
                        learned.stamp,
                        learned.count,
                    ):
                        return candidate
                return None
            # A new request needs fresh interpretation. Legacy speech grammars
            # cannot supply a fallback for a missing or invalidated semantic link.
            return None
        found = [s for s in options if s.plan.matches(text, s.hall)]
        return found[0] if len(found) == 1 else None

    @staticmethod
    def initialize(db):
        db.executescript("""
        CREATE TABLE IF NOT EXISTS skills(
          id TEXT PRIMARY KEY, area TEXT NOT NULL, body TEXT NOT NULL, stamp TEXT NOT NULL,
          targets INTEGER NOT NULL, validated INTEGER NOT NULL,
          issue TEXT NOT NULL DEFAULT '', paused INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS program_skills(
          id TEXT PRIMARY KEY, area TEXT NOT NULL, body TEXT NOT NULL, stamp TEXT NOT NULL,
          targets INTEGER NOT NULL, validated INTEGER NOT NULL,
          issue TEXT NOT NULL DEFAULT '', paused INTEGER NOT NULL DEFAULT 0);
        CREATE VIEW IF NOT EXISTS all_skills AS SELECT * FROM skills UNION ALL SELECT * FROM program_skills;
        CREATE TABLE IF NOT EXISTS attempts(
          turn TEXT PRIMARY KEY, skill TEXT NOT NULL, ts INTEGER NOT NULL,
          path TEXT NOT NULL, ok INTEGER NOT NULL, action_ms INTEGER, verify_ms INTEGER,
          audio_ms INTEGER, rounds INTEGER, tokens INTEGER, reason TEXT NOT NULL,
          speech_ms INTEGER, reply_usd REAL);
        CREATE INDEX IF NOT EXISTS attempts_key ON attempts(skill, ts);
        CREATE TABLE IF NOT EXISTS relations(
          origin TEXT PRIMARY KEY, hall TEXT NOT NULL, evidence TEXT NOT NULL,
          paused INTEGER NOT NULL DEFAULT 0);
        """)

    def remember_hall(self, origin, target, evidence):
        """Private commissioning only. A transcript cannot assert a spatial fact."""
        if not label(origin) or not label(target) or origin == target:
            raise ValueError("Invalid relation")
        with closing(self.connect()) as db, db:
            row = db.execute(
                """SELECT s.body FROM skills s JOIN attempts a ON a.skill=s.id
                                WHERE a.turn=? AND a.ok=1 AND s.area=? AND s.issue=''""",
                (evidence, origin),
            ).fetchone()
            if not row or json.loads(row[0])[1:] != ["light", "off", [target]]:
                raise ValueError("Require a confirmed single-room receipt")
            db.execute(
                "INSERT INTO relations(origin,hall,evidence) VALUES(?,?,?)",
                (origin, target, evidence),
            )

    def available(self, area):
        if not label(area):
            return []
        with closing(self.connect()) as db:
            db.execute("PRAGMA busy_timeout=60")
            rows = db.execute(
                """SELECT s.id,s.body,s.stamp,s.targets,r.hall,
                (SELECT speech_ms FROM attempts a WHERE a.skill=s.id AND a.ok=1 AND a.ts>=?
                 ORDER BY a.ts DESC, a.rowid DESC LIMIT 1) FROM all_skills s
                LEFT JOIN relations r ON s.area=r.origin AND r.paused=0
                WHERE s.area=? AND s.issue='' AND s.paused=0 AND s.validated BETWEEN ? AND ?
                ORDER BY s.validated DESC LIMIT 100""",
                (
                    int(time.time()) - 900,
                    area,
                    int(time.time()) - MAX_AGE,
                    int(time.time()) + 1,
                ),
            )
            active = []
            for uuid, body, stamp, count, hall, duration in rows:
                p = Plan.decode(body)
                if (
                    p.id == uuid
                    and p.origin == area
                    and re.fullmatch(STAMP, stamp)
                    and 1 <= count <= 24
                    and (hall is None or label(hall))
                ):
                    active.append(Skill(p, stamp, count, hall, duration))
            return active

    def match(self, area, text, *, semantic=False):
        return self.resolve(area, text, self.available(area), semantic=semantic)

    def observe(self, data, *, commissioned=False, lesson=None, semantic=False):
        """Persist one idempotent receipt, or quarantine a failed fast attempt."""
        area, turn = data.get("voice_area"), data.get("id")
        route = data.get("learning", {})
        fast = route.get("path") in ("reflex", "learned")
        if (
            not label(area)
            or not isinstance(turn, str)
            or not re.fullmatch(TURN, turn)
            or not caption(data)
            or not data.get("finished")
            or "submitted" not in data.get("times_ms", {})
        ):
            return None
        calls = candidates(data)
        call = calls[0] if len(calls) == 1 else {}
        skill = verified(call, area)
        delivered = data.get("outcome") == "answer_written" and not data.get("failure")
        previous = None
        if not fast and (not delivered or not skill):
            # Slow ASR can let the planner finish first. Quarantine a
            # matching failed operation even if no shortcut was attempted.
            if not call or commissioned:
                return None
            previous = self.match(area, caption(data), semantic=semantic)
            if not previous:
                return None
            name, args = previous.plan.operation()
            if call.get("name") != name:
                return None
            actual = call.get("arguments", {})

            def resolved(s):
                if not isinstance(s, dict):
                    return {}
                return dict(s, room=area) if s.get("room") == "here" else s

            if name == "home_control":
                if (
                    not isinstance(actual.get("steps"), list)
                    or [resolved(s) for s in actual["steps"]] != args["steps"]
                ):
                    return None
            elif name == "combined_control":
                controls = actual.get("home_control", {}).get("steps")
                if (
                    not isinstance(controls, list)
                    or [resolved(s) for s in controls] != args["home_control"]["steps"]
                    or resolved(actual.get("television")) != args["television"]
                ):
                    return None
            elif resolved(actual) != args:
                return None
        proven = (
            not fast
            and delivered
            and skill
            and type(lesson) is Lesson
            and lesson.proves(data, skill)
        )
        if not fast and not commissioned and not previous and not proven:
            if semantic:
                return None
            # An instruction inferred from a pronoun or clarification is not a lesson.
            active = self.available(area)
            hall = next((s.hall for s in active if s.hall), None)
            if not skill.plan.matches(caption(data), hall):
                return None
        sid = route.get("id") if fast else (previous or skill).plan.id
        if not isinstance(sid, str) or not re.fullmatch(KEY, sid):
            return None
        stamp = int(datetime.fromisoformat(data["started"]).timestamp())
        if stamp > time.time() + 1:
            return None
        successful = bool(skill and sid == skill.plan.id and delivered)
        reason = ""
        if not successful:
            result = call.get("result")
            status = result.get("status") if isinstance(result, dict) else None
            reason = (route.get("status") or status) if delivered else "interrupted"
        if reason not in (
            "",
            "partial",
            "sent",
            "changed",
            "unavailable",
            "interrupted",
            "not_enabled",
            "approval_required",
            "local_control_required",
            "unknown_room",
        ):
            reason = "unconfirmed"
        route_name = route["path"] if fast else "model"
        responses = [e for e in data.get("events", []) if e.get("event") == "response"]
        # A speculative request can incur cost even if cancelled before usage arrives.
        known = not fast or route.get("generation_started") is False
        rounds = len(responses) if known else None
        tokens = [
            e.get("usage", {}).get("total_tokens")
            if isinstance(e.get("usage"), dict)
            else None
            for e in responses
        ]
        token_count = (
            sum(tokens)
            if known and all(type(t) is int and t >= 0 for t in tokens)
            else None
        )
        timing = data["times_ms"]
        speech = timing.get("input_end")
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT area,stamp,validated FROM all_skills WHERE id=?", (sid,)
            ).fetchone()
            if (fast or previous) and (not row or row[0] != area):
                return None
            if row and row[2] > stamp:
                return None
            added = db.execute(
                "INSERT OR IGNORE INTO attempts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    turn,
                    sid,
                    stamp,
                    route_name,
                    int(successful),
                    elapsed(data, call.get("start_ms")),
                    elapsed(data, call.get("end_ms")),
                    elapsed(data, timing.get("first_write")),
                    rounds,
                    token_count,
                    reason,
                    round(speech)
                    if type(speech) in (float, int)
                    and 0 < speech < 20000
                    and successful
                    and not commissioned
                    else None,
                    reply_cost(data.get("model"), responses) if known else None,
                ),
            )
            if not added.rowcount:
                return None
            if successful:
                # A rollback must still be able to decode every row in the old table.
                table = "program_skills" if skill.plan.kind == "ordered" else "skills"
                db.execute(
                    f"""INSERT INTO {table}(id,area,body,stamp,targets,validated)
                            VALUES (?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                            body=excluded.body, stamp=excluded.stamp, targets=excluded.targets, validated=excluded.validated, issue=''""",
                    (
                        sid,
                        area,
                        json.dumps(skill.plan.body),
                        skill.stamp,
                        skill.count,
                        stamp,
                    ),
                )
            else:
                self._issue(db, sid, reason)
        if successful and proven:
            self._link(lesson, skill)
        if not successful:
            self._drop(sid)
        return sid

    @staticmethod
    def _issue(db, sid, reason):
        db.execute("UPDATE skills SET issue=? WHERE id=?", (reason, sid))
        db.execute("UPDATE program_skills SET issue=? WHERE id=?", (reason, sid))

    def flag(self, sid, reason):
        if reason not in ("correction", "changed", "unconfirmed", "interrupted"):
            raise ValueError("Unknown flag")
        self._drop(sid)
        with closing(self.connect()) as db, db:
            self._issue(db, sid, reason)

            if reason == "correction":
                row = db.execute(
                    "SELECT body FROM all_skills WHERE id=?", (sid,)
                ).fetchone()
                if row:
                    lesson = Plan.decode(row[0])
                    if "light" in lesson.kinds:
                        area = lesson.origin
                        for room in (
                            s.room for s in lesson.effects if s.kind == "light"
                        ):
                            db.execute(
                                "UPDATE relations SET paused=1 WHERE origin=? AND hall=?",
                                (area, room),
                            )

    def change(self, sid, change):
        _preference(sid, change)
        if change["action"] == "forget":
            self._drop(sid)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            act = change["action"]
            rel = next(
                (
                    name
                    for (name,) in db.execute("SELECT origin FROM relations")
                    if key(["relation", name]) == sid
                ),
                None,
            )
            if rel is not None:
                if act == "forget":
                    db.execute("DELETE FROM relations WHERE origin=?", (rel,))
                else:
                    db.execute(
                        "UPDATE relations SET paused=? WHERE origin=?",
                        (act == "pause", rel),
                    )
                return
            if not db.execute("SELECT 1 FROM all_skills WHERE id=?", (sid,)).fetchone():
                raise LookupError
            if act == "forget":
                db.execute("DELETE FROM program_skills WHERE id=?", (sid,))
                db.execute("DELETE FROM skills WHERE id=?", (sid,))
                db.execute(
                    "DELETE FROM relations WHERE evidence IN (SELECT turn FROM attempts WHERE skill=?)",
                    (sid,),
                )
                db.execute("DELETE FROM attempts WHERE skill=?", (sid,))
            else:
                db.execute(
                    "UPDATE program_skills SET paused=? WHERE id=?",
                    (act == "pause", sid),
                )
                db.execute(
                    "UPDATE skills SET paused=? WHERE id=?", (act == "pause", sid)
                )

    def report(self):
        """Only derived facts, real measurements and private turn links reach the dashboard."""
        skills, relations = [], []
        with closing(self.connect()) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            # The console can start read-only just before the bridge upgrades its DB.
            current = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='view' AND name='all_skills'"
            ).fetchone()
            table = "all_skills" if current else "skills"
            for row in db.execute(f"SELECT * FROM {table} ORDER BY validated DESC, id"):
                p = Plan.decode(row["body"])
                origin, kind, action, rooms = p.body[:4]
                runs = list(
                    db.execute(
                        "SELECT * FROM attempts WHERE skill=? ORDER BY ts, rowid",
                        (p.id,),
                    )
                )
                first = next(a for a in runs if a["ok"] and a["path"] == "model")
                quick = [a for a in runs if a["ok"] and a["path"] != "model"]
                no_generation = [a for a in quick if a["rounds"] == 0]
                action_times = [
                    a["action_ms"] for a in quick if a["action_ms"] is not None
                ]
                median = (
                    round(statistics.median(action_times)) if action_times else None
                )
                issue = row["issue"] or (
                    "expired" if row["validated"] < time.time() - MAX_AGE else ""
                )
                skills.append(
                    {
                        "id": p.id,
                        "area": origin,
                        "rooms": rooms,
                        "kind": kind,
                        "action": action,
                        "phrase": p.phrase(),
                        "inverse": p.phrase(True),
                        "targets": row["targets"],
                        "validated": row["validated"],
                        "paused": bool(row["paused"]),
                        "issue": issue,
                        "first": first["turn"],
                        "latest": runs[-1]["turn"],
                        "first_ms": first["action_ms"],
                        "repeat_ms": median,
                        "last_verify_ms": runs[-1]["verify_ms"],
                        "attempts": len(runs),
                        "success": sum(a["ok"] for a in runs),
                        "fast": len(quick),
                        "no_generation": len(no_generation),
                        "saved_ms": sum(first["action_ms"] - t for t in action_times)
                        if action_times and first["action_ms"] is not None
                        else None,
                        "saved_tokens": first["tokens"] * len(no_generation)
                        if first["tokens"] and no_generation
                        else None,
                        "saved_usd": round(first["reply_usd"] * len(no_generation), 6)
                        if first["reply_usd"] is not None and no_generation
                        else None,
                        "recent": [dict(a) for a in reversed(runs[-6:])],
                    }
                )
            for row in db.execute("SELECT * FROM relations ORDER BY origin"):
                relations.append(
                    dict(
                        id=key(["relation", row["origin"]]),
                        area=row["origin"],
                        hall=row["hall"],
                        evidence=row["evidence"],
                        paused=bool(row["paused"]),
                    )
                )
        return {
            "skills": skills,
            "relations": relations,
            "expiry_days": MAX_AGE // 86400,
        }


def _socket_path(path):
    root = Path(path)
    if root.name != "learning.sock":
        raise ValueError("Invalid preference socket")
    private_root(root.parent)
    return root


def _local_peer(sock, unit=None):
    if not hasattr(socket, "SO_PEERCRED"):
        # On other Unix platforms the private parent and file modes apply.
        return unit is None
    pid, uid, _ = struct.unpack(
        "3i",
        sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")),
    )
    if pid <= 0 or uid != os.getuid():
        return False
    if unit is None:
        return True
    # Optional Linux deployment: an unrelated service under the same account
    # must not be able to edit the owner's preferences.
    return any(
        line.endswith("/" + unit)
        for line in Path(f"/proc/{pid}/cgroup").read_text().splitlines()
    )


def _preference(sid, change):
    if (
        not isinstance(sid, str)
        or not re.fullmatch(KEY, sid)
        or not isinstance(change, dict)
        or set(change) != {"action"}
        or change["action"] not in ("pause", "resume", "forget")
    ):
        raise ValueError("Invalid learning preference")
    return (change["action"] + " " + sid + "\n").encode("ascii")


def request_change(path, sid, change):
    """The console can send a preference but never an arbitrary DB or device request."""
    message = _preference(sid, change)
    path = _socket_path(path)
    st = path.lstat()
    if not stat.S_ISSOCK(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise PermissionError("Insecure preferences socket")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(3)
        sock.connect(str(path))
        if not _local_peer(sock):
            raise PermissionError("Wrong preference server")
        sock.sendall(message)
        sock.shutdown(socket.SHUT_WR)
        response = sock.recv(1)
    if response == b"?":
        raise LookupError
    if response != b"+":
        raise OSError("Preference was not acknowledged")


async def preference_server(book, path, unit=None):
    """Local-only, one fixed-format preference per peer, no device capability."""
    path = _socket_path(path)
    if unit is not None and (
        not hasattr(socket, "SO_PEERCRED")
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}\.service", unit)
    ):
        raise ValueError("Invalid editor unit")

    async def handle(reader, writer):
        try:
            if not _local_peer(writer.get_extra_info("socket"), unit):
                return
            async with asyncio.timeout(1):
                line = await reader.readline()
                if await reader.read(1):
                    return
            op = re.fullmatch(rb"(pause|resume|forget) ([a-f0-9]{24})\n", line)
            if not op:
                return
            try:
                await asyncio.to_thread(
                    book.change, op[2].decode(), {"action": op[1].decode()}
                )
                writer.write(b"+")
            except LookupError:
                writer.write(b"?")
            await writer.drain()
        except (OSError, ValueError, sqlite3.Error, TimeoutError):
            pass
        finally:
            writer.close()

    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.bind(str(path))
        path.chmod(0o600)
        return await asyncio.start_unix_server(handle, sock=sock, limit=48)
    except BaseException:
        sock.close()
        raise
