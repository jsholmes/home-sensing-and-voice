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

RULES = (
    ht.PARALLEL_RULES
    + """
Use stopwatch for timing without an alarm. Start two named watches with ONE call, name and also. If two names are missing call prepare_pair, then ask what to call them. On a quick reply with two names use ONE start with name and also. Never invent labels. Name one watch to pause, lap, resume, stop or reset it. Clear the stopwatch means reset. Use list only to read all. The bridge handles ambiguous names. Watches end on bridge restart. A lap keeps counting. After starting, say just “Started.”
Use timer for a countdown with an alarm. For a named timer use status and its name only. Use scope rooms ONLY for an explicit request across rooms. Give room and remaining time for running timers only unless asked for paused ones. Mention omitted results and unknown rooms. This is a spoken summary limited to visible timers. Never claim to have displayed a screen. No cross-room edits. A timed intermission with automatic playback is unsupported. Offer a manual break or an alarm instead, and wait for the choice.
For an app search or installation question, use only find_tv_app with the
exact app name. Never launch an app to check whether it is installed.
If absent and store_available, offer to open the App Store. The viewer
handles installation. Only after an explicit request to open the software App Store, use
television open_store. Never install or pay. Never substitute a similar app.
For ordered actions, other combinations across devices and TV, or conditions
on initial state, call room_program ONCE. Use light/fan on/off/set,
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
)


MEDIA_RULES = """
For a music start, combine the requested operations in a single music call,
action play. Use volume only for a spoken initial level, 1–50. A request for solitude cannot use if_idle. No ability to determine who is alone. Decline without any writes. Use dim=true
for “dim the lights and start my music” locally, no separate light action.
Use if_idle=true for “only if it won't interrupt anyone”. This protects
playback and grouping, never establishes that no people are nearby.
Do not apply those options to a TV. A named album needs query and kind album.
For an unclear “this record” ask which record, never guess. If context names
it, use that catalog title. An earlier verified_title and music_search_terms are sufficient for a clear current reference like ‘this record’. If occupied, do not retry. Report partial outcomes
separately. Only confirmed playback can be followed by local dimming.
Goal boundaries. Use the exact appliance the speaker named. If a part is
unsupported, explain it before doing any other part and ask which subset they
want. No substitute actions. A window is not a shade, a projector screen is
not a blind, and a pool heater is not a room thermostat. For spa temperature
use home_control kind pool, room Pool, the named heater and its own approval.
For "switch from X to Y" request viewing start for Y. The named initial source must match before any change.
Game input selection cannot launch, save, pause or power a console. Only a receiver capability can control game volume. Otherwise decline. A movie preset needs
an explicit request. Never invent an absolute setting for a relative request.

When this is a projection room, raising the projection screen means end viewing,
never move a window covering. A TV skip is one fixed jump. It cannot skip a
specific time, an intro, credits or an episode. Apple TV transport cannot
operate a game. For a pool light use a named pool circuit with its approval,
never a group of room lights. A temporary hold needs a schedule capability.
If the sound source is unclear from a complaint, inspect TV and music status
or ask which one. "This thermostat" is local. Check the local heater and
named pool equipment before asking the speaker for a device name.
For a named countdown, include its name on reads and changes. Never start a plain
timer to stand in for a delayed action. For video title searches on screen use
video show_search. An app launch needs a name, never a store substitution.
Use room_program for relative changes to local lights or shades. Use action
adjust with signed value in percentage points, 2 to 20 in magnitude. Dim these
lights a little means light adjust -5, preserving differences and off lamps.
Drop the shades another ten percent means shade adjust -10. Raise is positive.
Only these adjustments may be paired with each other. No room, name, or when.
For an absolute level use set. Never replace a relative change with set.
For combinations involving TV volume or opening an app use ONE room_program.
It may include a single television step (pause, resume, or open_app with app)
and, only where tv_volume is available, one tv_volume step (down/up with relative value,
set/lower_to/raise_to with explicit value, or movie for the movie preset).
Example: pause the TV and lower it by 2 means steps
[{"kind":"television","action":"pause"},{"kind":"tv_volume","action":"down","value":2}].
For opening Netflix together with lighting use kind television, action open_app,
app Netflix. Never combine a viewing start or end with another AV operation.
“Turn up the movie volume” means tv_volume up. Only use action movie for a preset request without a direction.
For a room that is off, first ask about starting the room if you cannot do
the whole request. Never promise a later action or a picture from a source
receipt. Unknown app, source or volume means stop, not a silent fallback.
"""


def specification(media=False, volume=False):
    """Derive the program vocabulary from capabilities present on both peers."""
    if not media:
        return SPEC
    import copy

    spec = copy.deepcopy(SPEC)
    fields = spec["parameters"]["properties"]["steps"]["items"]["properties"]
    fields["app"] = {
        "type": "string",
        "description": "Installed app name, required only for television open_app.",
    }
    fields["action"]["enum"].extend(["open_app", "adjust"])
    fields["value"]["description"] = (
        "Value for set or TV audio. For adjust use signed percentage points, negative to dim or lower."
    )
    if volume:
        fields["kind"]["enum"].append("tv_volume")
        fields["action"]["enum"].extend(["up", "down", "lower_to", "raise_to", "movie"])
    spec["description"] = (
        "Run ordered room steps. TV playback or app launch can include receiver level if enabled. A viewing power change must be the last and only AV step."
    )
    return spec


def named_countdown(words):
    """Only narrow a countdown operation by an unambiguous spoken label."""
    if not isinstance(words, str):
        return None
    text = " ".join(words.casefold().strip(" .!?").split())
    m = re.search(
        r"\b(?:the|my|our) ([a-z][a-z'-]*(?: [a-z][a-z'-]*){0,2}) timer(?: please)?$",
        text,
    )
    if not m:
        return None
    label = m[1]
    if set(label.split()) & {
        "last",
        "next",
        "current",
        "active",
        "other",
        "running",
        "first",
        "second",
        "third",
        "only",
        "recent",
        "new",
        "old",
        "minute",
        "hour",
        "countdown",
        "remaining",
        "paused",
        "that",
        "this",
        "all",
        "any",
        "and",
        "or",
    }:
        return None
    return label


def relative_clause(clause):
    """Bind signed percentage points to an explicit, local relative request."""
    t = " ".join(clause.casefold().strip(" ,.!?").split())
    t = re.sub(
        r"^(?:(?:hey jarvis,?|jarvis,?|please|can you|could you|would you) )+", "", t
    )
    t = re.sub(r"(?: (?:please|from where they are now|in here|here))+$", "", t)
    hit = re.fullmatch(
        r"(dim|brighten|drop|lower|raise|open|close|lift) (?:(?:these|the|our|my) )?(lights|shades|blinds) (.+)",
        t,
    )
    if not hit:
        return None
    verb, device, quantity = hit.groups()
    kind = "light" if device == "lights" else "shade"
    if kind == "light" and verb not in ("dim", "brighten", "lower", "raise"):
        return None
    if kind == "shade" and verb in ("dim", "brighten"):
        return None
    sign = 1 if verb in ("brighten", "raise", "open", "lift") else -1
    if kind == "light" and quantity in ("a little", "a bit", "slightly"):
        return kind, 5 * sign
    hit = re.fullmatch(
        r"(?:by (?:another )?|another )([a-z]+|[0-9]{1,2})\s*(?:%|per ?cent|(?:percentage )?points)",
        quantity,
    )
    if not hit:
        return None
    token = hit[1]
    names = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split()
    value = (
        int(token) if token.isdecimal() else names.index(token) if token in names else 0
    )
    return (kind, sign * value) if 2 <= value <= 20 else None


def command_clauses(text):
    text = " ".join(text.replace("’", "'").split())
    pieces = re.split(r"[,;!?]\s*|\.\s+|\s+(?:and(?: then)?|then|while)\s+", text)
    return [re.sub(r"^(?:and(?: then)?|then|while) ", "", p.strip()) for p in pieces]


def control_words(text, *, audio):
    """Scope modifiers only where a separate command has its own target.

    Preserve shared verbs and directions ("turn the volume and lights down"),
    pronouns, corrections and ambiguous clauses in either check.
    """
    kept = []
    target_seen = False
    for clause in command_clauses(text):
        sound = bool(
            re.search(
                r"\b(?:tv|television|movie|film|volume|audio|sound|receiver|speakers?|marantz|louder|quieter|softer)\b",
                clause,
            )
        )
        device = bool(
            re.search(
                r"\b(?:shades?|blinds?|curtains?|drapes?|lights?|lamps?|fans?)\b",
                clause,
            )
        )
        if not sound and not device:
            kept.append(clause)
            continue
        if sound == device or re.search(
            r"\b(?:it|them|instead|actually|no|don't|not)\b", clause
        ):
            return text
        # "Turn down the lights and TV volume" shares a verb. Only split
        # when each side starts its own instruction, in either word order.
        if not re.match(
            r"^(?:(?:(?:hey )?jarvis|please|(?:could|can|would) you) )*"
            r"(?:turn|switch|set|roll|raise|raising|lower|lowering|dim|brighten|drop|lift|open|close|pull|shut|bring|put|increase|decrease|reduce)\b",
            clause,
        ):
            return text
        if sound == audio:
            target_seen = True
            kept.append(clause)
    return " ".join(kept) if target_seen else text


MUSIC_OPTIONS = {
    "volume": {
        "type": "integer",
        "minimum": 1,
        "maximum": 50,
        "description": "Only a specific requested initial Sonos percent for play, never TV or a guess.",
    },
    "if_idle": {
        "type": "boolean",
        "description": "True only for play if it will not interrupt existing playback.",
    },
    "dim": {
        "type": "boolean",
        "description": "Only true for an explicit simple request to dim local lights AND start music. Never invent a level.",
    },
}


def mask_music_title(text, args):
    """Match only catalog text actually spoken as the object of play.

    Keep all surrounding conditions, locations, levels and other clauses.
    Catalog strings can only mask the title slot, never provide instructions.
    """
    query = args.get("query")
    if not isinstance(query, str) or not 0 < len(query) <= 100:
        return text
    title = " ".join(query.casefold().replace("’", "'").replace("-", " ").split())
    if not title or re.search(
        r"\b(?:only if|unless|except|without interrupting|provided that|if (?:i|it|we|the|this)|when (?:the|i)|at volume|volume \d+|in here|in this room|and (?:then|dim|start|play|turn|set|raise|lower|change)|everywhere|after dinner)\b|\d+ ?%|[;:/@]",
        title,
    ):
        return text
    # A short explicit album/track name may start with an ordinary preposition.
    # Preserve a trailing place or second instruction when it is outside that name.
    pattern = rf"\b((?:play|start|put on) (?:(?:the )?(?:album|record|track|song|playlist) )?){re.escape(title)}(?=$|[, ]|[.?!]$)"
    return re.sub(pattern, r"\1selection", text, count=1)


def music_modifiers(words, args):
    """A missing condition must never collapse a compound request to plain play."""
    present = MUSIC_OPTIONS.keys() & args.keys()
    action = args.get("action")
    if action not in ("play", "resume", "next", "previous"):
        return not present
    if not isinstance(words, str) or not words.strip():
        return not present
    text = " ".join(words.casefold().replace("’", "'").replace("-", " ").split())
    if len(text) > 300:
        return False
    text = re.sub(
        r"^(?:(?:hey jarvis|jarvis|please|can you|would you|could you|okay|ok)[, ]+)+",
        "",
        text,
    )
    text = mask_music_title(text, args)
    text = re.sub(r"[, .?!]+$", "", text)
    if re.search(
        r"^(?:if|when|after|once|before|later|tomorrow|do not|don't|never)\b|\b(?:when (?:i|we|it|the|this|that)|after (?:dinner|the|this|that)|in \w+ (?:minutes?|hours?)|as soon as|once the)\b",
        text,
    ) and (not present or not text.startswith("if ")):
        return False
    if (
        not args.get("query")
        and not args.get("station")
        and re.search(
            r"\b(?:play|put on|start) (?:that|this) (?:album|record|song|track)\b", text
        )
    ):
        return False
    if not present and not re.search(
        r"\b(?:only if|unless|if|without (?:disturbing|interrupting)|interrupt(?:ing)?|disturb(?:ing)?|dim (?:the |my |these )?lights?|volume|as long as|provided|when i|later|everywhere|all rooms|except|instead of)\b|\d+ *(?:%|per ?cent)",
        text,
    ):
        return True
    if any(args[k] is not True for k in present - {"volume"}):
        return False
    if action != "play" or not present:
        return False
    # Accept only an explicit idle-playback condition, never a guessed presence.
    condition = r"(?:only )?if (?:it (?:won't|doesn't|will not|does not) interrupt (?:anyone|anybody)(?: else)?|(?:the |this )?(?:speaker|room|sonos) is (?:free|idle)|nothing (?:else )?is playing)"
    clean, n = re.subn(rf"^(?:{condition})[, ]+|[, ]+(?:{condition})$", "", text)
    if n != int("if_idle" in present):
        return False
    text = clean.strip(", ")
    clean, n = re.subn(
        r"^dim (?:the |these |my )?lights(?: in here)?[, ]+and |[, ]+and dim (?:the |these |my )?lights(?: in here)?$",
        "",
        text,
    )
    if n != int("dim" in present):
        return False
    text = clean.strip(", ")
    if "volume" in present:
        level = args["volume"]
        if type(level) is not int or not 1 <= level <= 50:
            return False
        ones = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
        tens = ("", "", "twenty", "thirty", "forty", "fifty")
        spelled = (
            ones[level]
            if level < 20
            else tens[level // 10] + (" " + ones[level % 10] if level % 10 else "")
        )
        clean, n = re.subn(
            rf" (?:at |with (?:the )?)?(?:a |the )?volume (?:of |at |to )?(?:{level}|{spelled})(?: ?%| per ?cent)?(?=$| in | on )| at (?:{level}|{spelled})(?: ?%| per ?cent)(?=$| in | on )",
            "",
            text,
        )
        if n != 1:
            return False
        text = clean
    room = " ".join(args.get("room", "here").casefold().replace("-", " ").split())
    if room != "here":
        if (
            "dim" in present
            or not re.fullmatch(r"[a-z0-9][a-z0-9' ]{0,47}", room)
            or re.search(
                r"\b(?:and|or|if|all|every|except|other|when|unless|but|not|no|here|everywhere)\b",
                room,
            )
        ):
            return False
        text, n = re.subn(
            rf" (?:in|on) (?:the |my )?{re.escape(room)}(?: sonos| speaker)?$", "", text
        )
        if n != 1:
            return False
    else:
        text = re.sub(r" (?:in here|in this room|here|on this speaker)$", "", text)
    # Neither a fallback station nor a local queue resolves a missing title.
    if not (args.get("query") or args.get("station")) and not re.fullmatch(
        r"(?:play|start|put on|turn on|resume) (?:my |the |some )?(?:music|songs|tunes|playlist|queue|sonos)",
        text,
    ):
        return False
    if re.search(
        r"\b(?:and|then|or|if|unless|except|without|when|tomorrow|later|after|before|don't|stop|never|not|interrupt|until|at volume|volume|in|on the|everywhere|rooms|tv|receiver|lights?|screen|projector|movie|speaker)\b|[;:!?%]",
        text,
    ):
        return False
    return bool(
        re.fullmatch(r"(?:play|start|put on|turn on|resume) [a-z0-9'., &]+", text)
    )


def local_zone_question(text):
    """A missing room in a local question should not fetch all zones."""
    return bool(
        isinstance(text, str)
        and re.search(
            r"\b(?:this room|in here|this thermostat|right here)\b", text, re.I
        )
        and not re.search(
            r"\b(?:other|across|every|all|each|versus|compare|than|rest|else|whole)\b",
            text,
            re.I,
        )
    )


def zone_delta(words, step):
    """One immediate change in whole degrees, bound to the spoken zone."""
    if (
        set(step) != {"kind", "action", "room", "value"}
        or type(step.get("value")) is not int
    ):
        return False
    room = step.get("room")
    if not isinstance(room, str) or not isinstance(words, str) or len(words) > 180:
        return False
    room = " ".join(room.casefold().split())
    if not re.fullmatch(r"[a-z0-9][a-z0-9 '-]{0,47}", room) or re.search(
        r"\b(?:all|each|every|whole|any|except|and|or|if|before|after|until|through|tomorrow|later|for|by|when|once|unless|not|other|pool|spa|outside|tub|upstairs|downstairs|schedule)\b",
        room,
    ):
        return False
    text = " ".join(
        re.sub(r"[,.?!]", " ", words.casefold().replace("°", " degrees ")).split()
    )
    text = re.sub(
        r"^(?:(?:hey jarvis|jarvis|okay|ok|please|can you|would you|could you) )+",
        "",
        text,
    )
    text = re.sub(r"(?: (?:please|now|thanks))+$", "", text)
    action = step["action"]
    size = step["value"]
    local = room in ("here", "this room", "current room")
    where = (
        r"(?:here|in here|this room|the room)"
        if local
        else rf"(?:(?:the |my |our )?{re.escape(room)})"
    )
    obj = rf"(?:{where}|it)" if local else where
    equipment = r"(?:the |my )?(?:thermostat|temperature|setpoint|set point)"
    loc = rf"(?:(?:in |for )?{where})"
    target = (
        rf"(?:{equipment}(?: {loc})?|{where} (?:thermostat|temperature))"
        if local
        else rf"(?:{equipment} {loc}|{where} (?:thermostat|temperature))"
    )
    if action == "set" and 55 <= size <= 82:
        # An explicit destination is an absolute set, even with a direction.
        # Bind the proposed value and room before allowing that reading.
        tens = ("fifty", "sixty", "seventy", "eighty")[size // 10 - 5]
        ones = (
            "",
            "one",
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
        )[size % 10]
        spelled = tens + ("[ -]" + ones if ones else "")
        absolute = rf"to (?:{size}|{spelled})(?: degrees?(?: f| fahrenheit)?)?"
        device = r"(?:(?:the|my) |this )?(?:heat|heating|air conditioning|thermostat|temperature|set ?point)"
        area = rf"(?:{device} {loc}|{where} (?:heat|thermostat|temperature))"
        zone = rf"(?:{area}|{device})" if local else area
        return any(
            re.fullmatch(p, text)
            for p in (
                rf"(?:raise|increase|bump up|lower|decrease|reduce|turn|set|put|move|bump) {zone}(?: up| down)? {absolute}",
                rf"(?:turn|move|put|bump) (?:up|down) {zone} {absolute}",
                rf"(?:warm|cool) {obj}(?: up| down)? {absolute}",
            )
        )
    if action not in ("raise_target", "lower_target") or not 1 <= size <= 5:
        return False
    up = action == "raise_target"
    verb = "warm" if up else "cool"
    adj = "warmer" if up else "cooler"
    change = r"(?:raise|increase|bump up)" if up else r"(?:lower|decrease|reduce)"
    direction = "up" if up else "down"
    number = ("", "(?:a|one)", "two", "three", "four", "five")[size]
    amount = rf"(?:{number}|{size}) degrees?(?: f| fahrenheit)?"
    patterns = (
        rf"{verb} {obj} (?:by )?{amount}",
        rf"(?:make|get) {obj} {amount} {adj}",
        rf"(?:make it )?{amount} {adj} {loc}",
        rf"{change} {target} (?:by )?{amount}",
        rf"(?:turn|move|put|bump) {target} {direction} (?:by )?{amount}",
        rf"(?:turn|move|put|bump) {direction} {target} (?:by )?{amount}",
        rf"(?:turn|move|put|bump) {equipment} {direction} (?:by )?{amount} {loc}",
    )
    return any(re.fullmatch(p, text) for p in patterns)


def relative_climate_intent(text):
    return bool(
        re.search(
            r"\b(?:warmer|cooler|warm|cool|thermostat|temperature|degrees?|set ?point|heat)\b",
            text,
        )
        and re.search(
            r"\b(?:warmer|cooler|raise|lower|increase|decrease|reduce|up|down|by|another|a bit|a little|few|couple)\b|\b(?:warm|cool)\b.*(?:\bdegrees?\b|°)",
            text,
        )
    )


def conflicts(words, steps):
    """Reject incompatible target classes, even if the proposed schema is valid.

    This only subtracts authority. It never converts language into an action.
    """
    if not isinstance(words, str):
        return False
    text = " ".join(words.casefold().replace("’", "'").split())
    kinds = {
        step.get("kind")
        for step in steps
        if isinstance(step, dict) and isinstance(step.get("kind"), str)
    }
    if (
        kinds & {"light", "speaker"}
        and re.search(
            r"\b(?:play|put on|start) (?:my |the |some |this |that )?(?:record|album|music|jazz|playlist|track|song|tunes|sonos)\b",
            text,
        )
        and re.search(r"\b(?:dim|lights?|volume|speakers?)\b", text)
    ):
        # A light-only or level-only proposal drops the requested playback.
        return True
    # A goal can mention a familiar device while requiring evidence or a
    # capability that is absent. Do not quietly implement a different goal.
    actions = {
        (s.get("kind"), s.get("action"))
        for s in steps
        if isinstance(s, dict)
        and isinstance(s.get("kind"), str)
        and isinstance(s.get("action"), str)
    }
    if "climate" in kinds and re.search(
        r"\b(?:except|every room|everywhere|all rooms|whole (?:house|home)|do not|don't|never|avoid|instead of|unless|leave it alone|by tomorrow|tonight|later|at midnight)\b",
        text,
    ):
        return True
    if "climate" in kinds and (
        any(a in ("raise_target", "lower_target") for k, a in actions)
        or relative_climate_intent(text)
    ):
        return not (len(steps) == 1 and zone_delta(words, steps[0]))
    if any(action == "adjust" for kind, action in actions):
        clauses = re.split(r"\s+and(?: then)?\s+|\s+then\s+", text)
        expected = [relative_clause(s) for s in clauses]
        proposed = [
            (s.get("kind"), s.get("value"))
            for s in steps
            if s.get("action") == "adjust"
        ]
        return (
            None in expected
            or expected != proposed
            or len(proposed) != len(steps)
            or len(steps) > 2
        )
    if kinds and any(relative_clause(c) for c in command_clauses(text)):
        return True
    if not kinds:
        return False
    if re.search(
        r"\b(?:except|excluding|leave (?:it|that) alone|cancel that|never mind|as (?:it|they) (?:was|were)|put .* back the way|undo (?:it|that|my|your|the))\b",
        text,
    ):
        return True
    if re.search(r"\b(?:pool|spa) cover\b", text) or any(
        k == "pool" and a in {"open", "close", "stop"} for k, a in actions
    ):
        return True
    if "tv_volume" in kinds and re.search(
        r"\b(?:don't|do not|never|not|instead of|cancel)\b", text
    ):
        return True
    if "light" in kinds and re.search(r"\b(?:pool|spa) lights?\b", text):
        return True
    levels = control_words(text, audio=False) if kinds & {"light", "shade"} else text
    if (
        ("light", "set") in actions
        and re.search(r"\b(?:a (?:bit|little)|slightly|by|another)\b", levels)
        and not re.search(r"\b(?:to|at)\s+(?:\d+|[a-z]+ (?:per ?cent|percent))", levels)
    ):
        return True
    if "climate" in kinds and re.search(
        r"\b(?:schedules?|until|through (?:the )?night|temporarily|for (?:a|an|[\w-]+) (?:hours?|minutes?)|by (?:a|an|[\w-]+) degrees?)\b",
        text,
    ):
        return True
    if "television" in kinds:
        transport = {action for k, action in actions if k == "television"}
        if transport & {"skip_forward", "skip_backward"} and re.search(
            r"\b(?:episode|chapter|opening|credits|intro|recap|trailer|commercials?|ads?|adverts?|seconds?|minutes?|hours?|exactly|beginning|restart|rewind by)\b|\d+[:.]\d+|\d+\s*(?:s|m|h|secs?|mins?|hrs?)\b",
            text,
        ):
            return True
        if (
            transport & {"pause", "resume", "skip_forward", "skip_backward"}
            and re.search(
                r"\b(?:game|gaming|x ?box|play ?station|ps ?5|nintendo)\b", text
            )
            and not re.search(r"\b(?:apple tv|movie|film)\b", text)
        ):
            return True
    if {"tv_volume", "speaker"} & kinds:
        if re.fullmatch(
            r"(?:(?:hey )?jarvis[, ]+)?(?:(?:it'?s|that'?s|it is|that is) )?(?:way |much )?too (?:loud|quiet|soft)[ .!?]*",
            text,
        ):
            return True
        if "tv_volume" in kinds and re.search(
            r"\b(?:maximum|max|full blast|all the way up)\b", text
        ):
            return True
    if "shade" in kinds:
        # A window treatment is distinct from a window actuator or display.
        if re.search(r"\b(?:garage|skylight|pool cover|lift door)\b", text):
            return True
        if re.search(
            r"\b(?:projection|projector|movie|cinema|tv) screen\b", text
        ) or re.search(
            r"\b(?:raise|lift|retract|stow|put away|put up|lower|drop|close|open) (?:the )?screen\b|\bscreen (?:up|down|away)\b",
            text,
        ):
            return True
        if re.search(r"\bwindows?\b", text) and not re.search(
            r"\b(?:shades?|blinds?|curtains?|drapes?|window coverings?)\b", text
        ):
            return True
        if re.search(
            r"\b(?:slightly|a little|further|another|a bit)\b|\bby [\w-]+\s*(?:%|per ?cent\b|(?:percentage )?points?\b)",
            levels,
        ) and any(k == "shade" and a in {"open", "close", "set"} for k, a in actions):
            return True
    if "climate" in kinds and re.search(
        r"\b(?:spa|hot tub|pool heater|pool water|swimming pool)\b", text
    ):
        return True
    if "tv_volume" in kinds and re.search(
        r"\b(?:game|gaming|console|x ?box|play ?station(?: ?5)?|ps ?5|nintendo|sonos|music speaker|mute|unmute)\b",
        text,
    ):
        return True
    if (
        "speaker" in kinds
        and re.search(
            r"\b(?:tv volume|movie volume|receiver|projector|marantz|game audio)\b",
            text,
        )
        and not re.search(r"\b(?:sonos|music speaker)\b", text)
    ):
        return True
    if (
        "timer" in kinds
        and re.search(r"\b(?:then|afterwards?|when .* ends?|and then)\b", text)
        and re.search(r"\b(?:resume|play|turn|switch|start the|bring .*back)\b", text)
    ):
        return True
    return False


def proposals_to_check(proposals):
    """Collect writes with a real target. Share this rule with offline reviews."""
    changes = []
    for name, args in proposals:
        if not isinstance(args, dict):
            continue
        if name in ("home_control", "room_program") and not args.get("preview"):
            steps = args.get("steps")
            if isinstance(steps, list):
                changes.extend(s for s in steps if isinstance(s, dict))
        elif name in ("tv_volume", "timer", "television") and ht.writes(name, args):
            changes.append(dict(args, kind=name))
    return changes


def movie_batch(tools, words, proposals):
    """Translate only a complete, equivalent representation of the same request."""
    if getattr(tools, "movie", False) is not True:
        return
    requested = ht.movie_request(words, tools.area)
    if not requested or requested["action"] != "start" or not requested.get("app"):
        return
    steps = []
    schemas = {s["name"]: s["parameters"] for s in tools.specs}
    for name, args in proposals:
        if (
            not isinstance(name, str)
            or name not in schemas
            or not ht.validate(schemas[name], args)
        ):
            return
        if (
            name == "room_program"
            and len(proposals) == 1
            or name == "home_control"
            and not args.get("preview")
        ):
            steps.extend(dict(step) for step in args["steps"])
        elif name in ("viewing_session", "television", "tv_volume"):
            steps.append(
                dict(args, kind="viewing" if name == "viewing_session" else name)
            )
        else:
            return
    expected = [
        dict(kind="viewing", action="start", source="apple_tv"),
        dict(kind="television", action="open_app", app=requested["app"]),
        dict(kind="light", action="set", value=requested.get("dim", 15)),
        dict(kind="tv_volume", action="movie"),
    ]
    for step in steps:
        if step.pop("room", "here").casefold() not in ("here", tools.area.casefold()):
            return
        if step not in expected:
            return
        expected.remove(step)
    if not expected:
        return requested


async def compatible(tools, proposals):
    """Check the first-party speech for a proposed write, across all entry points."""
    if getattr(tools, "media_programs", False) is not True:
        return True
    changes = proposals_to_check(proposals)
    if not changes:
        return True
    words = await speech(tools)
    if getattr(tools, "movie_levels", False) is True and ht.preference_intent(words):
        return False
    if ht.path_intent(words):
        return False
    if getattr(tools, "lighting", False) is True and ht.protects_lighting_request(
        words, tools.area
    ):
        return False
    if getattr(tools, "receiver", False) is True and ht.receiver_request(
        words, tools.area
    ):
        return False
    if getattr(tools, "position", False) is True and ht.transfer_intent(words):
        return False
    if getattr(tools, "position", False) is True and ht.position_request(
        words, tools.area
    ):
        return False
    if getattr(tools, "movie", False) is True and ht.named_setup_intent(words):
        return False
    if getattr(tools, "movie", False) is True and ht.movie_request(words, tools.area):
        # A single lamp/app proposal must never silently drop the rest of a movie session.
        return False
    return bool(words) and not conflicts(words, changes)


class Invalid(Exception):
    pass


def require(value, reason="invalid"):
    if not value:
        raise Invalid(reason)


def viewing_fields(tools, request):
    """Constrain a reviewed local route. HA proves both ends under lock."""
    action = request["action"]
    source = request.get("source")
    allowed = {s["name"]: s["parameters"] for s in tools.specs}.get("viewing_session")
    fields = {
        k: v for k, v in request.items() if k in {"source", "action", "from_source"}
    }
    if (
        not tools.viewing
        or not source
        or not allowed
        or not ht.validate(allowed, fields)
    ):
        return
    previous = request.get("from_source")
    if action == "end" and previous is None:
        return {"source": source}
    if (
        action != "start"
        or not tools.startup
        or tools.panel
        or source not in ht.START_LABELS
        or previous == source
        or (previous is not None and previous not in ht.START_LABELS)
    ):
        return
    return {"source": source, **({"_from": previous} if previous else {})}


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
        elif name in ("television", "viewing_session", "tv_volume"):
            group = [dict(args, kind="viewing" if name == "viewing_session" else name)]
        else:
            raise Invalid("separate_request")
        steps.extend(dict(s) for s in group)
        owners.extend([index] * len(group))
    require(
        "room_program" in schemas
        and ht.validate(schemas["room_program"], {"steps": steps})
    )
    media = 0
    audio = 0
    for s in steps:
        kind = s["kind"]
        require(kind == "viewing" or "from_source" not in s)
        if s["action"] == "adjust":
            require(
                getattr(tools, "media_programs", False) is True
                and "home_control" in schemas
                and kind in ("light", "shade")
            )
            require(
                set(s) <= {"action", "kind", "room", "value"}
                and type(s.get("value")) is int
                and 2 <= abs(s["value"]) <= 20
            )
            require(
                s.get("room", "here").casefold() in ("here", tools.area.casefold()),
                "wrong_room",
            )
            s["room"] = "here"
            continue
        if kind in DEVICES:
            require(
                "home_control" in schemas
                and s["action"] in DEVICES[kind]
                and not ({"source", "app"} & s.keys())
            )
            require((s["action"] == "set") == ("value" in s))
            s.setdefault("room", "here")
        elif kind == "television":
            require(
                "television" in schemas
                and s["action"] in ("pause", "resume", "open_app")
            )
            require(set(s) <= {"kind", "action", "room", "when", "app"})
            require((s["action"] == "open_app") == ("app" in s))
            if "app" in s:
                require(
                    getattr(tools, "media_programs", False) is True
                    and re.sub("[^a-z0-9]", "", s["app"].casefold()) != "appstore",
                    "separate_request",
                )
            s.setdefault("room", "here")
            media += 1
        elif kind == "tv_volume":
            require(
                getattr(tools, "media_programs", False) is True
                and "tv_volume" in schemas
            )
            require(
                s["action"] in ("movie", "up", "down", "set", "lower_to", "raise_to")
            )
            # A program's volume capability is pinned to the verified Apple TV
            # input. A separate receiver operation can address an active console.
            require(set(s) <= {"kind", "action", "room", "value", "when"})
            args = {k: v for k, v in s.items() if k not in ("kind", "when")}
            require(ht.validate(schemas["tv_volume"], args))
            require(
                s.get("room", "here").casefold() in ("here", tools.area.casefold()),
                "wrong_room",
            )
            if s["action"] == "movie":
                require("value" not in s)
            elif s["action"] in ("up", "down"):
                require(1 <= s.get("value", 2) <= 10)
            else:
                require("value" in s and 0 <= s["value"] <= 100)
            s["room"] = "here"
            audio += 1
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
            require(set(s) <= {"kind", "action", "source", "when", "from_source"})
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
    require(media <= 1 and audio <= 1, "overlap")
    if audio:
        require(not any(s["kind"] == "viewing" for s in steps), "separate_request")
        require(
            all(
                s.get("room", "here").casefold() in ("here", tools.area.casefold())
                for s in steps
                if s["kind"] == "television"
            ),
            "wrong_room",
        )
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

    def resolve(clause):
        return ht.viewing_effect(
            clause,
            tools.area,
            av.get("source", "current"),
            panel=tools.panel,
            start=start,
            transitions=getattr(tools, "media_programs", False),
        )

    intent = resolve(text)
    require(not intent or len(steps) == 1, "need_explicit_request")
    if not intent:
        clauses = [
            s.strip(" ,.!?")
            for s in re.split(
                r"\s+(?:and(?: then)?|then)\s+|\s*,\s+(?!and\b|then\b)", text
            )
        ]
        require(len(clauses) == len(steps), "need_explicit_request")
        intent = resolve(clauses[-1])
        if not intent and not re.search(r"\bthen\b", text):
            intent = resolve(clauses[0])
            clauses = clauses[1:] + clauses[:1]
        others = [s for s in steps if s is not av]
        for clause, step in zip(clauses[:-1], others, strict=True):
            require(device_clause(clause, step, tools.area), "need_explicit_request")
    require(intent, "need_explicit_request")
    av.update(intent)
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
            if kind == "tv_volume":
                require(
                    row.get("confirmed") is True
                    and row.get("source") == "apple_tv"
                    and type(row.get("level")) is int
                    and 0 <= row["level"] <= 100,
                    "unconfirmed",
                )
                if step["action"] in ("set", "lower_to", "raise_to"):
                    require(row["level"] == step["value"], "unconfirmed")
            if kind == "television" and step["action"] == "open_app":
                require(row.get("verified_app") is True, "unconfirmed")
            elif kind == "television":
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
                    "level",
                    "verified_app",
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
        if kind == "shade" and "shade_states" in row:
            details = row["shade_states"]
            n = row.get("targets")
            require(
                type(n) is int
                and 0 < n <= 24
                and isinstance(details, dict)
                and 0 < len(details) <= 8
                and all(
                    k
                    in (
                        "opening",
                        "closing",
                        "unknown",
                        "unavailable",
                        "open",
                        "closed",
                        "partial",
                        "open_position_unknown",
                    )
                    and type(v) is int
                    and 0 < v <= n
                    for k, v in details.items()
                )
                and sum(details.values()) == n,
                "unconfirmed",
            )
            receipts[-1]["shade_states"] = dict(details)
    if ack and all(r["status"] == "ok" for r in receipts[:-1]):
        tools.program_ack = "Done." if ack == "Already off." else ack
    return [
        summarize([r for j, r in enumerate(receipts) if owners[j] == i])
        for i in range(max(owners) + 1)
    ]


async def execute(tools, proposals, *, reviewed=False, expected=None):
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
        if not reviewed:
            require(await compatible(tools, proposals), "need_explicit_request")
        steps, owners = compile_calls(tools, proposals)
        for s in steps:
            if not reviewed and s["kind"] == "tv_volume":
                narrowed = tools.volume_direction(s["action"])
                require(narrowed, "direction_conflict")
                s["action"] = narrowed
        # compile_calls permits one viewing operation, without conditions
        # or competing media. Only parallel proposals may be reordered.
        av = next((s for s in steps if s["kind"] == "viewing"), None)
        if av is not None:
            if reviewed:
                require(len(proposals) > 1 or steps[-1] is av, "need_explicit_request")
                effect = viewing_fields(tools, av)
                require(effect, "need_explicit_request")
                av.pop("from_source", None)
                av.update(effect)
            else:
                require(not any("from_source" in s for s in steps))
                words = await speech(tools)
                av = local_intent(words, tools, steps)
                if steps[-1] is not av:
                    require(
                        not re.search(r"\bthen\b", words, re.IGNORECASE),
                        "need_explicit_request",
                    )
            if steps[-1] is not av:
                idx = steps.index(av)
                steps.append(steps.pop(idx))
                owners.append(owners.pop(idx))
        require(alive(), "blocked")
        require(len(json.dumps({"steps": steps})) <= 2048)
        request = {"steps": steps}
        if expected is not None:
            require(
                reviewed
                and len(proposals) == 1
                and proposals[0][0] == "room_program"
                and isinstance(expected, str)
                and re.fullmatch("[0-9a-f]{64}", expected),
                "blocked",
            )
            request["_expect"] = expected
        prepared = await tools._exchange("room_prepare", request, "room_prepare")
        require(
            prepared.get("status") == "prepared",
            prepared.get("status", "unavailable")
            if prepared.get("status") not in ("ok", "sent")
            else "unavailable",
        )
        if expected is not None:
            require(
                prepared.get("bound") is True and prepared.get("facts") == {}, "changed"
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
    "Room count-up clock, no alarm. Optional name. To start two at once use name AND also in this ONE call. If two requested without names, prepare_pair asks for both. list reads every watch in the speaking room. Memory only.",
    ht.obj(
        {
            "action": ht.choices(
                "start",
                "status",
                "pause",
                "resume",
                "lap",
                "stop",
                "reset",
                "list",
                "prepare_pair",
            ),
            "name": ht.NAME,
            "also": ht.NAME,
        },
        "action",
    ),
)


def watch_label(value):
    if not isinstance(value, str):
        return None
    value = " ".join(value.split()).casefold()
    if not re.fullmatch(r"[a-z0-9][a-z0-9 '-]{0,30}[a-z0-9]|[a-z0-9]", value):
        return None
    if value in (
        "all",
        "also",
        "every",
        "both",
        "another",
        "here",
        "default",
        "untitled",
        "stopwatch",
        "the",
        "first",
        "other",
        "second",
        "new",
        "one",
        "two",
    ) or re.search(r"\b(?:and|or|then|timer|timers|stopwatches?|please)\b", value):
        return None
    return value


def timer_scope(words, args):
    """Label visible timers only when the user requested a room breakdown."""
    text = " ".join(words.casefold().split()) if isinstance(words, str) else ""
    whole = bool(
        re.search(r"\b(?:timers?|countdowns?)\b", text)
        and re.search(
            r"\b(?:(?:all|every|each|other|both|different) rooms?|whole house|by room|around the house|across the house|throughout the house|everywhere)\b",
            text,
        )
    )
    if whole:
        if args.get("action") != "status" or set(args) - {"action", "scope"}:
            return None
        if re.search(
            r"\b(?:cancel|stop|delete|add|set|remove|pause|start|reset|resume|increase|decrease|clear)\b",
            text,
        ):
            return None
        return {"action": "status", "scope": "rooms"}
    if "scope" in args:
        spoken = named_countdown(words)
        if (
            spoken
            and args.get("action") == "status"
            and set(args) <= {"action", "name", "scope"}
            and args.get("name", spoken).casefold() == spoken
        ):
            return {"action": "status", "name": spoken}
        return None
    return args


def match_clock(words, args):
    """Require explicit names for named clock changes, including parallel starts."""
    if not isinstance(words, str) or len(words) > 260:
        return False
    text = " ".join(
        re.sub(r"[,.!?\"“”]", " ", words.casefold().replace("’", "'"))
        .replace("stop watch", "stopwatch")
        .split()
    )
    action = args.get("action")
    if re.search(
        r"\b(?:don't|cancel my timer|do not|never|not|except|when|once|after|unless|until|in the|in my|in another|in our|elsewhere|upstairs|downstairs|tomorrow|later|instead)\b",
        text,
    ):
        return False
    if re.search(
        r"\b(?:timers?|alarms?|seconds?|minutes?|hours?|countdowns?)\b", text
    ) and action not in ("status", "list"):
        return False
    labels = [watch_label(args[k]) for k in ("name", "also") if k in args]
    if "also" in args and ("name" not in args or action != "start"):
        return False
    if not all(labels) or len(set(labels)) != len(labels):
        return False
    if re.search(
        r"\b(?:don't|do not|turn|switch|open|close|start (?:a |the )?(?:film|movie|game)|play my|instead of)\b",
        text,
    ):
        return False
    if "unnamed" in labels and action == "start":
        return False
    if (
        action == "start"
        and not labels
        and "stopwatch" not in text
        and not re.search(
            r"\b(?:time me|start timing|time this|time how long|count up|time us)\b",
            text,
        )
    ):
        return False
    if (
        not labels
        and "stopwatch" not in text
        and action not in ("start", "status", "list")
    ):
        return action in ("lap", "resume", "stop", "pause", "reset") and text in (
            action,
            action + " it",
            action + " please",
        )

    if action == "prepare_pair":
        return not labels and bool(
            re.search(r"\b(?:two|2|a pair of)\b.*\bstopwatches\b", text)
        )
    if len(labels) == 2 and action == "start" and "stopwatch" not in text:
        return bool(
            re.fullmatch(
                r"(?:please )?(?:(?:begin|start)(?: them| both)?(?: as| called)? |(?:name|call) them )?"
                + re.escape(labels[0])
                + r" (?:and|plus) "
                + re.escape(labels[1])
                + r"(?: please)?",
                text,
            )
        )
    if labels or "stopwatch" in text:
        if "stopwatch" not in text and not (
            action in ("status", "list", "lap", "stop", "pause", "resume") and labels
        ):
            return False
        if action == "list":
            return not labels
        if action != "status" and not re.search(
            {
                "start": r"\b(?:start|begin|time|run|set|launch|create)\b",
                "pause": r"\b(?:pause|freeze|hold)\b",
                "stop": r"\b(?:stop|finish|end)\b",
                "resume": r"\b(?:resume|continue|restart|keep|unpause)\b",
                "lap": r"\b(?:lap|split)\b",
                "reset": r"\b(?:reset|clear|remove|delete|erase|zero)\b",
            }.get(action, r"(?!)"),
            text,
        ):
            return False
        if any(not re.search(r"\b" + re.escape(n) + r"\b", text) for n in labels):
            return False
        if len(labels) == 2:
            return bool(
                re.search(
                    r"\b"
                    + re.escape(labels[0])
                    + r" (?:and|plus) "
                    + re.escape(labels[1])
                    + r"\b",
                    text,
                )
            )
        if (
            re.search(r"\b(?:stopwatches|and|both|two|another|2|plus)\b", text)
            and action != "status"
        ):
            return False
        if not labels and (
            re.search(r"\b(?:named|called|labelled|labeled|for)\b", text)
            or re.search(
                r"\b(?:the|my|our|a) (?!(?:stopwatch|room stopwatch)\b)[a-z0-9]+(?: [a-z0-9]+)? stopwatch\b",
                text,
            )
            or re.search(
                r"\b(?:start|pause|resume|stop|reset|clear|lap) (?!a |the |my |our |this |that |room )[a-z0-9]+ stopwatch\b",
                text,
            )
        ):
            return False
    return True


class Stopwatch:
    """Local elapsed clocks advance on the same monotonic timeline. No scheduled work."""

    LIMIT = 8

    def __init__(self):
        self.rooms = {}
        self.pairs = {}

    def call(self, area, action, *, follow_pair=False, **opts):
        import time

        if opts.keys() - {"name", "also"} or action not in (
            "start",
            "list",
            "prepare_pair",
            "status",
            "lap",
            "resume",
            "stop",
            "pause",
            "reset",
        ):
            return {"status": "invalid"}
        labels = [watch_label(opts[k]) for k in ("name", "also") if k in opts]
        if ("unnamed" in labels and action == "start") or (
            (action in ("list", "prepare_pair") and opts)
            or ("also" in opts and (action != "start" or "name" not in opts))
            or not all(labels)
            or len(set(labels)) != len(labels)
        ):
            return {"status": "invalid"}
        clocks = self.rooms.setdefault(area.casefold(), {})
        now = time.monotonic()

        if action == "prepare_pair":
            if len(clocks) + 2 > self.LIMIT:
                return {"status": "limit"}
            self.pairs[area.casefold()] = now
            return {"status": "need_names", "started": False}
        pending = self.pairs.pop(area.casefold(), None)
        if follow_pair and (
            pending is None
            or not 0 <= now - pending <= 45
            or len(labels) != 2
            or action != "start"
        ):
            return {"status": "need_explicit_request"}

        def snapshot(label):
            start, base, _ = clocks[label]
            return dict(
                name=label or "unnamed",
                state="running" if start is not None else "stopped",
                elapsed_seconds=round(
                    base + (now - start if start is not None else 0.0), 1
                ),
            )

        if action == "list" or (not labels and len(clocks) > 1):
            if action in ("list", "status"):
                return dict(
                    status="ok",
                    total=len(clocks),
                    watches=[snapshot(k) for k in sorted(clocks)],
                )
            return dict(
                status="need_name", names=[k or "unnamed" for k in sorted(clocks)]
            )
        if len(labels) == 2:
            if any(k in clocks for k in labels):
                return {"status": "already_exists"}
            if len(clocks) + 2 > self.LIMIT:
                return {"status": "limit"}
            clocks.update({k: (now, 0.0, None) for k in labels})
            return dict(status="ok", watches=[snapshot(k) for k in labels], total=2)
        key = labels[0] if labels and labels[0] != "unnamed" else ""
        if not labels and key not in clocks and len(clocks) == 1 and action != "start":
            if action == "reset":
                return dict(status="need_name", names=list(clocks))
            key = next(iter(clocks))
        if action == "reset":
            if key not in clocks and labels:
                return {"status": "not_started"}
            clocks.pop(key, None)
            return {"status": "ok", "state": "reset", "elapsed_seconds": 0}
        if key not in clocks:
            if action != "start":
                return {"status": "not_started"}
            if len(clocks) >= self.LIMIT:
                return {"status": "limit"}
            clocks[key] = (now, 0.0, None)
            return dict(status="ok", **snapshot(key))
        start, base, last = clocks[key]
        elapsed = base + (now - start if start is not None else 0.0)
        data = {"status": "ok"}
        if action in ("pause", "stop"):
            if start is None:
                data["already"] = True
            start, base = None, elapsed
        elif action in ("start", "resume"):
            if start is not None:
                data["already"] = True
            elif action == "start":
                start, base, last = now, 0.0, None
            else:
                start = now
        elif action == "lap":
            if start is None:
                return dict(status="not_running", **snapshot(key))
            data["lap_seconds"] = round(elapsed - (last or 0), 1)
            last = elapsed
        clocks[key] = (start, base, last)
        return dict(data, **snapshot(key))
