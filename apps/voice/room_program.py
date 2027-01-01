"""Compile room actions and interpret guarded steps over one authenticated turn.

No generated Python, URLs, identifiers, service names or durable continuations.
The adapter resolves capabilities independently and consumes a preparation once.
"""

import asyncio
import json
import re

if __package__:
    from . import home_tools as ht
else:
    import home_tools as ht

DEVICES = {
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
STEP = ht.obj(
    {
        "kind": ht.choices(*DEVICES, "television", "viewing"),
        "action": ht.choices(
            "on", "off", "set", "open", "close", "pause", "resume", "start", "end"
        ),
        "room": {
            "type": "string",
            "description": "Default here. Specify only a room named by the speaker.",
        },
        "name": {"type": "string", "description": "Only a named light, fan or shade."},
        "value": {"type": "integer", "description": "Set percentage only."},
        "source": ht.choices("apple_tv", "current", "xbox", "ps5", "game", "switch"),
        "when": ht.choices("always", *PREDICATES),
    },
    "kind",
    "action",
)
SPEC = ht.tool(
    "room_program",
    "Execute one ordered program of authorized changes. Conditional steps use initial state. Check the whole plan first.",
    ht.obj(
        {"steps": {"type": "array", "items": STEP, "minItems": 1, "maxItems": 6}},
        "steps",
    ),
)

RULES = """
Use stopwatch alone for elapsed time, timing an activity without a duration or
a count-up. Say just “Started.” after starting. A lap keeps it running. It is local to this room and resets on a
bridge restart. Use timer for a duration with an alarm. Never ask for a duration
for a stopwatch. For an app search or installation question, call find_tv_app with the exact app name. Do not confuse a TV app with a movie. If absent and store_available
offer to open the App Store. Only after an explicit request to open it, use
television open_store. Never install or pay. Never substitute a similar app.
For independent lights/shades together with TV pause or resume, send home_control
and television together in one response. For ordered actions, other combinations
across devices and TV, or conditions on initial state, call room_program ONCE. Use light/fan on/off/set,
shade open/close/set, television pause/resume, or viewing start/end for the
local display when viewing_session is offered. Use at most one TV action.
Use when ONLY if asked for that condition: playing/paused refer to the local
player, lights_on means any local light on, lights_off means all local lights off.
Each condition applies only to that step. Never guess a missing state.
For an explicit local viewing change it must be last, with other explicit
unconditional room changes first. A request to turn off a film/movie/show means
end Apple TV viewing, source apple_tv. Never substitute pause. For instance,
"bring up the lights and switch off the film" means room_program with steps
[{"kind":"light","action":"on"},{"kind":"viewing","action":"end","source":"apple_tv"}].
For a single viewing change use viewing_session as usual. Do not invent actions,
timed events or conditions. Keep approvals, web search and sensitive actions
separate. A rejected plan had no effect. Report only confirmed steps, briefly
note skipped, sent or uncertain ones, never retry a write, never describe the
physical movement as verified. Never read tool or status names aloud.
"""


class Invalid(Exception):
    pass


def require(value, reason="invalid"):
    if not value:
        raise Invalid(reason)


def compile_calls(tools, proposals):
    """Lower typed instructions and ordinary parallel function calls to one IR."""
    schemas = {s["name"]: s["parameters"] for s in tools.specs}
    steps, owners = [], []
    for index, (name, args) in enumerate(proposals):
        require(name in schemas and ht.validate(schemas[name], args))
        if name == "room_program" and len(proposals) == 1:
            group = args["steps"]
        elif name == "home_control" and not args.get("preview"):
            group = args["steps"]
            require(all(s["kind"] in DEVICES for s in group), "separate_request")
        elif name in ("television", "viewing_session"):
            group = [dict(args, kind="viewing" if name == "viewing_session" else name)]
        else:
            raise Invalid("separate_request")
        steps.extend(dict(s) for s in group)
        owners.extend([index] * len(group))
    require(ht.validate(SPEC["parameters"], {"steps": steps}))
    media = 0
    for s in steps:
        kind = s["kind"]
        if kind in DEVICES:
            require(
                "home_control" in schemas
                and s["action"] in DEVICES[kind]
                and "source" not in s
            )
            require((s["action"] == "set") == ("value" in s))
            s.setdefault("room", "here")
        elif kind == "television":
            require("television" in schemas and s["action"] in ("pause", "resume"))
            require(set(s) <= {"kind", "action", "room", "when"})
            s.setdefault("room", "here")
            media += 1
        else:
            require(
                tools.viewing
                and "viewing_session" in schemas
                and s["action"] in ("start", "end")
            )
            require(
                s.get("room", "here").casefold() in ("here", tools.area.casefold()),
                "wrong_room",
            )
            s.pop("room", None)
            require(set(s) <= {"kind", "action", "source", "when"})
            require(
                all(a.get("when", "always") == "always" for a in steps),
                "need_explicit_request",
            )
            require(
                s["action"] == "end"
                or tools.startup
                and s.get("source") in ht.START_LABELS
            )
            media += 1
    require(media <= 1, "overlap")
    return steps, owners


async def speech(tools):
    trace = tools.turn.trace
    ready = getattr(trace, "user_ready", None)
    if ready and not ready.is_set():
        try:
            await asyncio.wait_for(ready.wait(), 1.4)
        except TimeoutError:
            return None
    user = trace.data.get("user", {}) if trace else {}
    if user.get("state") == "complete" and user.get("source") == "realtime":
        return user.get("text")
    return None


def local_intent(words, tools, steps):
    """Validate the AV instruction against its own complete, positive clause.
    Do not accept an embedded command in a question, quote or negative clause.
    """
    require(isinstance(words, str) and 1 <= len(words) <= 320, "need_explicit_request")
    text = words.casefold().replace("’", "'").strip()
    text = re.sub(r"^(?:hey )?jarvis[, ]+", "", text)
    require(
        not re.search(
            r"\b(?:not|never|if|unless|except|without|when|maybe|instead|ignore|say|repeat|pretend|quote|or|before|after|later|wait|until|tomorrow|couldn't|don't|dont|can't|won't|shouldn't|cancel|stop)\b|[;:\"“”]|\w[.!?]\s+\w",
            text,
        ),
        "need_explicit_request",
    )
    av = next(s for s in steps if s["kind"] == "viewing")
    start = av["action"] == "start"
    intent = ht.viewing_request(text, tools.area, panel=tools.panel, start=start)
    require(not intent or len(steps) == 1, "need_explicit_request")
    if not intent:
        clauses = [
            s.strip(" ,.!?")
            for s in re.split(
                r"\s+(?:and(?: then)?|then)\s+|\s*,\s+(?!and\b|then\b)", text
            )
        ]
        require(len(clauses) == len(steps), "need_explicit_request")
        intent = ht.viewing_request(
            clauses[-1], tools.area, panel=tools.panel, start=start
        )
        if not intent and not re.search(r"\bthen\b", text):
            intent = ht.viewing_request(
                clauses[0], tools.area, panel=tools.panel, start=start
            )
            clauses = clauses[1:] + clauses[:1]
        others = [s for s in steps if s is not av]
        for clause, step in zip(clauses[:-1], others, strict=True):
            require(device_clause(clause, step, tools.area), "need_explicit_request")
    require(intent, "need_explicit_request")
    proposed = av.get("source", "current")
    if intent == "current" or (
        intent == "game" and proposed in ("ps5", "xbox", "switch")
    ):
        intent = proposed
    require(
        proposed in ("current", intent)
        or (proposed == "game" and intent in ("ps5", "xbox", "switch")),
        "need_explicit_request",
    )
    require(not start or proposed == intent, "need_explicit_request")
    av["source"] = intent
    return av


def device_clause(clause, step, area):
    t = re.sub(
        r"^(?:(?:hey jarvis|jarvis|okay|please|can you|could you|would you|will you|go ahead and) )+",
        "",
        clause,
    )
    t = re.sub(r"\b(?:the|my|our|this) ", "", t).strip()
    t = re.sub(r" (?:now|please)$", "", t)
    name = step.get("name", "").casefold()
    room = step.get("room", "here").casefold()
    if room == "here":
        room = area.casefold()
    if room in ("all", "everywhere", "house", "whole house"):
        return False
    label = re.escape(room)
    if name:
        device = re.escape(name)
    else:
        device = {
            "light": r"(?:lights?|lighting)",
            "shade": r"(?:shades?|blinds?)",
            "fan": r"fans?",
        }[step["kind"]]
    obj = (
        rf"(?:{device} in {label}|{label} {device}"
        + (rf"|{device}(?: in here| here)?" if room == area.casefold() else "")
        + ")"
    )
    action = step["action"]
    if action in ("on", "off"):
        direction = "up" if action == "on" else "down"
        expr = (
            rf"(?:(?:turn|switch|put) (?:{action} {obj}|{obj} {action})|{obj} {action})"
        )
        if step["kind"] == "light" and action == "on":
            expr += rf"|bring (?:{direction} {obj}|{obj} {direction})"
    elif action in ("open", "close"):
        expr = (
            r"(?:open|raise)" if action == "open" else r"(?:close|lower)"
        ) + rf" {obj}"
    else:
        expr = rf"(?:dim|set|turn) {obj} (?:to )?{step['value']}(?:%| percent)"
    return bool(re.fullmatch(expr, t))


def select(steps, facts):
    """Interpret guards once on authenticated observations. Unknown is never false."""
    require(isinstance(facts, dict), "unavailable")
    indices = []
    for i, step in enumerate(steps):
        cond = step.get("when", "always")
        if cond != "always":
            key, wanted = PREDICATES[cond]
            actual = facts.get(key)
            require(
                actual
                in (
                    ("playing", "paused", "idle", "off")
                    if key == "playback"
                    else ("on", "off")
                ),
                "unavailable",
            )
            if actual != wanted:
                continue
        indices.append(i)
    return indices


def summarize(rows):
    if len(rows) == 1:
        return rows[0]
    if all(r["status"] == "ok" for r in rows):
        status = "ok"
    elif all(r["status"] == "skipped" for r in rows):
        status = "skipped"
    elif all(r["status"] == "not_executed" for r in rows):
        status = "not_executed"
    elif all(r["status"] in ("ok", "sent") for r in rows):
        status = "sent"
    else:
        status = "partial"
    return {"status": status, "steps": rows}


def report(tools, steps, owners, output, chosen):
    rows = output.get("steps")
    require(isinstance(rows, list) and len(rows) == len(steps), "unconfirmed")
    receipts = []
    ack = None
    for i, (step, row) in enumerate(zip(steps, rows, strict=True)):
        require(isinstance(row, dict) and type(row.get("status")) is str, "unconfirmed")
        kind = step["kind"]
        require(
            row.get("kind") == kind and row.get("action") == step["action"],
            "unconfirmed",
        )
        if i not in chosen:
            require(row["status"] == "skipped", "unconfirmed")
        if row["status"] == "ok":
            require(i in chosen, "unconfirmed")
            if kind in DEVICES:
                require(
                    type(row.get("targets")) is int
                    and 0 < row["targets"] <= 24
                    and type(row.get("confirmed")) is int
                    and row["confirmed"] == row["targets"],
                    "unconfirmed",
                )
            if kind == "television":
                require(
                    row.get("verified_playback")
                    == ("paused" if step["action"] == "pause" else "playing"),
                    "unconfirmed",
                )
        if kind == "viewing":
            if row["status"] in ("ok", "sent") and not row.get("already"):
                expected = step["source"]
                require(
                    expected == "current"
                    or row.get("source") == expected
                    or (
                        expected == "game"
                        and row.get("source") in ("ps5", "xbox", "switch")
                    ),
                    "unconfirmed",
                )
            ack = (
                ht.shutdown_ack(row, panel=tools.panel)
                if step["action"] == "end"
                else ht.startup_ack(row, step["source"])
            )
            if row["status"] == "ok":
                require(ack, "unconfirmed")
        # The full receipt stays private. Do not surface internal bindings or identifiers.
        receipts.append(
            {
                k: v
                for k, v in row.items()
                if k
                in {
                    "kind",
                    "action",
                    "status",
                    "reason",
                    "confirmed",
                    "targets",
                    "source",
                    "playback",
                    "verified_playback",
                    "dispatched",
                    "already",
                    "selected",
                    "stow_signals",
                    "service_off",
                    "projector_off",
                    "tv_off",
                    "receiver_off",
                    "player_wake",
                }
            }
        )
    if ack and all(r["status"] == "ok" for r in receipts[:-1]):
        tools.program_ack = "Done." if ack == "Already off." else ack
    return [
        summarize([r for j, r in enumerate(receipts) if owners[j] == i])
        for i in range(max(owners) + 1)
    ]


async def execute(tools, proposals):
    """One compile/observe/execute cycle. No replanning after a rejection or lost reply."""

    def alive():
        return (
            tools.turn.paired.is_set()
            and not tools.turn.finished.is_set()
            and not tools.broken
        )

    def refuse(reason):
        return [
            {
                "status": reason,
                **({"dispatched": False} if reason != "unconfirmed" else {}),
            }
            for _ in proposals
        ]

    if tools.used:
        return refuse("blocked")
    tools.used = True
    committed = False
    try:
        require(
            tools.programs
            and tools.native
            and tools.area
            and tools.playback
            and not tools.looked_on_web
            and not tools.searched
            and not tools.video_lookups
            and tools.sequence <= 3
            and alive(),
            "blocked",
        )
        steps, owners = compile_calls(tools, proposals)
        if any(s["kind"] == "viewing" for s in steps):
            words = await speech(tools)
            av = local_intent(words, tools, steps)
            if steps[-1] is not av:
                require(
                    not re.search(r"\bthen\b", words, re.IGNORECASE),
                    "need_explicit_request",
                )
                idx = steps.index(av)
                steps.append(steps.pop(idx))
                owners.append(owners.pop(idx))
        require(alive(), "blocked")
        require(len(json.dumps({"steps": steps})) <= 2048)
        prepared = await tools._exchange(
            "room_prepare", {"steps": steps}, "room_prepare"
        )
        require(
            prepared.get("status") == "prepared",
            prepared.get("status", "unavailable")
            if prepared.get("status") not in ("ok", "sent")
            else "unavailable",
        )
        indices = select(steps, prepared.get("facts"))
        require(alive(), "blocked")
        if not indices:
            return [{"status": "skipped", "dispatched": False} for _ in proposals]
        committed = True
        output = await tools._exchange("room_run", {"indices": indices}, "room_run")
        if output.get("dispatched") is False and output.get("status") not in (
            "ok",
            "sent",
            "partial",
        ):
            return refuse(output.get("status", "blocked"))
        return report(tools, steps, owners, output, indices)
    except Invalid as e:
        return refuse(str(e))
    except (ValueError, KeyError, TypeError, AttributeError):
        return refuse("unconfirmed" if committed else "invalid")


FIND_APP = ht.tool(
    "find_tv_app",
    "Search a paired TV's installed apps by name. Read only. No playback.",
    ht.obj(
        {
            "app": {"type": "string", "description": "Exact name of the app to check."},
            "room": {"type": "string", "description": "Omit for the speaking room."},
        },
        "app",
    ),
)

STOPWATCH = ht.tool(
    "stopwatch",
    "Room stopwatch for elapsed time. No alarm or countdown. Memory only until a bridge restart.",
    ht.obj(
        {
            "action": ht.choices(
                "start", "status", "pause", "resume", "lap", "stop", "reset"
            )
        },
        "action",
    ),
)


class Stopwatch:
    """Single event loop, one independent elapsed timer per paired room. No scheduled work."""

    def __init__(self):
        self.rooms = {}

    def call(self, area, action):
        import time

        key = area.casefold()
        now = time.monotonic()
        if action == "reset":
            self.rooms.pop(key, None)
            return {"status": "ok", "state": "reset", "elapsed_seconds": 0}
        if key not in self.rooms:
            if action != "start":
                return {"status": "not_started"}
            self.rooms[key] = (now, 0.0, None)
            return {"status": "ok", "state": "running", "elapsed_seconds": 0}
        start, base, last = self.rooms[key]
        elapsed = base + (now - start if start is not None else 0.0)
        data = {"status": "ok", "elapsed_seconds": round(elapsed, 1)}
        if action in ("pause", "stop"):
            if start is None:
                data["already"] = True
            start, base = None, elapsed
        elif action in ("start", "resume"):
            if start is not None:
                data["already"] = True
            elif action == "start":
                start, base, last = now, 0.0, None
                data["elapsed_seconds"] = 0
            else:
                start = now
        elif action == "lap":
            if start is None:
                return {"status": "not_running", "elapsed_seconds": round(elapsed, 1)}
            data["lap_seconds"] = round(elapsed - (last or 0), 1)
            last = elapsed
        elif action != "status":
            return {"status": "invalid"}
        self.rooms[key] = (start, base, last)
        return dict(data, state="running" if start is not None else "stopped")
