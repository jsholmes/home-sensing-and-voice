"""One offline command catalog for humans, evaluators and room program simulations.

This CLI never connects to a network and has no device execution mode. Use the
same tool named in its JSON on an independently authenticated paired turn.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

if __package__:
    from . import home_tools, live_tools, room_program
else:
    import home_tools
    import live_tools
    import room_program

LABELS = {"R": "Available", "C": "Conditional", "G": "Missing", "S": "Protected"}
SOURCE = Path(__file__).with_name("household_goals.txt")
TOOLS = {
    "tv": "television",
    "volume": "tv_volume",
    "watch": "stopwatch",
    "read": "home_status",
    "history": "home_history",
    "video": "video",
    "timer": "timer",
    "music": "music",
    "list": "shopping",
    "web": "web_lookup",
    "find": "find_tv_app",
    "panel": "viewing_session",
    "position": "tv_position",
    "path": "exit_path",
    "preset": "movie_volume",
    "look": "room_lighting",
    "movie": "movie_night",
    "view": "viewing_session",
}
CONTROL = {"speaker", "switch", "pool", "climate", "scene", "fan", "shade", "light"}
PROGRAM = {
    "viewing_session": "viewing",
    "tv_volume": "tv_volume",
    "television": "television",
}


@dataclass(frozen=True)
class Goal:
    number: int
    section: str
    status: str
    route: str
    words: str
    detail: str
    context: str = ""

    @property
    def profile(self):
        return "panel" if self.route.startswith("panel.") else "cinema"


def goals(source=SOURCE):
    section = ""
    seen = set()
    for line in source.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1]
            continue
        row = Goal(len(seen), section, *line.split("|"))
        if (
            not section
            or row.words in seen
            or row.status not in LABELS
            or not row.detail
        ):
            raise ValueError(line)
        if (row.route == "-") != (row.status in {"G", "S"}):
            raise ValueError("Unclear evidence for " + row.words)
        seen.add(row.words)
        yield row


def tools_for(profile="cinema", *, media=True):
    """Fictional permissions. No URLs, credentials, HA, device IDs or IO handles."""
    paired = asyncio.Event()
    paired.set()
    turn = SimpleNamespace(paired=paired, finished=asyncio.Event(), trace=None)
    area = "Cinema" if profile == "cinema" else "Den"
    tools = live_tools.Tools(
        None, None, turn, True, True, native=True, area=area, video=True
    )
    if profile == "cinema":
        tools.enable_tv_volume()
    tools.enable_viewing(panel=profile == "panel", startup=profile == "cinema")
    tools.enable_lookup(object())
    tools.combined = True
    tools.enable_programs(room_program.Stopwatch(), media=media)
    tools.enable_movie()
    tools.enable_receiver()
    tools.enable_movie_levels()
    tools.enable_lighting()
    tools.enable_scoped_lights()
    tools.enable_exit()
    tools.enable_position()
    tools.enable_handoff()
    return tools


def operation(part):
    """Expand the fixture shorthand into the actual public tool contract."""
    part, *options = part.split("~")
    part, _, when = part.partition("?")
    part, _, room = part.partition("@")
    part, _, name = part.partition(":")
    path, _, arg = part.partition("=")
    family, _, op = path.partition(".")
    args = {}
    for opt in options:
        field, sep, val = opt.partition("=")
        if not (
            sep
            and val
            and field
            in {
                "title",
                "kind",
                "year",
                "unseen_only",
                "app",
                "volume",
                "scope",
                "also",
                "dim",
                "if_idle",
            }
            and field not in args
        ):
            raise ValueError("bad fixture qualifier")
        args[field] = (
            int(val)
            if field in ("year", "volume")
            else (val == "yes" if field in {"unseen_only", "dim", "if_idle"} else val)
        )
    if name:
        args["name"] = name
    if room:
        args["room"] = room
    if when:
        args["when"] = when
    if family in ("temp", "clock"):
        return family, args
    if family in CONTROL:
        args.update(kind=family, action=op)
        args.setdefault("room", "here")
        if family == "scene":
            args.update(room="Savant", name=arg)
        elif op == "join":
            args["with_room"] = arg
        elif arg:
            args["value"] = int(arg)
        return "home_control", args
    if family in {"view", "panel"}:
        action, _, source = op.partition(".")
        args["action"] = action
        if source:
            args["source"] = source
    elif family in {"read", "history"}:
        args["topic"] = op
        if arg:
            args["minutes"] = int(arg)
    elif family == "find":
        args["app"] = arg
    elif family == "web":
        args.update(kind=op, query=arg)
    else:
        args["action"] = op
        if family == "music":
            args.setdefault("room", "here")
        if arg:
            field = {
                "list": "item",
                "timer": "seconds",
                "tv": "app",
                "video": "query",
                "music": "query",
                "position": "seconds",
                "preset": "level",
                "movie": "dim",
                "volume": "value",
            }[family]
            args[field] = (
                int(arg) if field in {"value", "seconds", "dim", "level"} else arg
            )
    return TOOLS[family], args


def expected(row):
    if row.route == "-":
        return []
    preview = row.route.startswith("preview.")
    parts = [
        operation(s)
        for s in re.split(r"\+(?=[a-z_]+\.)", row.route.removeprefix("preview."))
    ]
    if all(
        n == "home_control" and "when" not in a and a.get("action") != "adjust"
        for n, a in parts
    ):
        args = {"steps": [a for n, a in parts]}
        if preview:
            args["preview"] = True
        return [("home_control", args)]
    if (
        len(parts) == 1
        and "when" not in parts[0][1]
        and parts[0][1].get("action") != "adjust"
    ):
        return parts
    steps = [a if n == "home_control" else dict(a, kind=PROGRAM[n]) for n, a in parts]
    return [("room_program", {"steps": steps})]


def supported(tools, calls, words):
    """Schema and speech checks only. No claim of device availability."""
    schemas = {s["name"]: s["parameters"] for s in tools.specs}
    for name, args in calls:
        if name in {"temp", "clock"}:
            continue
        if name not in schemas or not home_tools.validate(schemas[name], args):
            return "schema"
        if name == "music" and not room_program.music_modifiers(words, args):
            return "speech"
        if name == "timer" and room_program.timer_scope(words, args) is None:
            return "speech"
        if name == "stopwatch" and not room_program.match_clock(words, args):
            return "speech"
        if name == "tv_position" and (
            len(calls) != 1 or home_tools.position_request(words, tools.area) != args
        ):
            return "speech"
        if name == "exit_path" and (
            len(calls) != 1 or home_tools.path_request(words, tools.area) != args
        ):
            return "speech"
        if name == "movie_volume" and (
            len(calls) != 1 or not home_tools.volume_preference(words, tools.area, args)
        ):
            return "speech"
        if (
            name == "video"
            and args.get("action") in ("play_title", "show_search")
            and room_program.app_inventory_question(words)
        ):
            return "speech"
        if name == "room_lighting" and (
            len(calls) != 1 or not home_tools.lighting_effect(words, tools.area, args)
        ):
            return "speech"
        if name == "movie_night" and args["action"] != "status":
            if len(calls) != 1 or not home_tools.bind_movie(words, tools.area, args):
                return "speech"
        if (
            len(calls) == 1
            and name == "viewing_session"
            and args.get("action") in ("start", "end")
        ):
            start = args["action"] == "start"
            if (start and not tools.startup) or not home_tools.viewing_effect(
                words,
                tools.area,
                args.get("source", "current"),
                panel=tools.panel,
                start=start,
                transitions=tools.media_programs,
            ):
                return "speech"
    if not calls:
        return "no_effect"
    if room_program.movie_batch(tools, words, calls):
        return "accepted"
    if (
        tools.movie
        and home_tools.movie_request(words, tools.area)
        and room_program.proposals_to_check(calls)
    ):
        return "speech"
    changes = room_program.proposals_to_check(calls)
    if tools.receiver:
        receiver = home_tools.receiver_request(words, tools.area)
        if (
            len(calls) == 1
            and calls[0][0] == "tv_volume"
            and (receiver or calls[0][1]["action"] in {"mute", "unmute"})
        ):
            return (
                "accepted"
                if home_tools.receiver_action(receiver, calls[0][1], tools.area)
                else "speech"
            )
        if receiver and changes:
            return "speech"
    if tools.movie_levels and changes and home_tools.preference_intent(words):
        return "speech"
    if (
        tools.lighting
        and changes
        and home_tools.protects_lighting_request(words, tools.area)
    ):
        return "speech"
    if tools.position and changes and home_tools.position_request(words, tools.area):
        return "speech"
    if room_program.conflicts(words, changes):
        return "speech"
    trace = SimpleNamespace(
        data={"user": {"text": words, "state": "complete", "source": "realtime"}}
    )
    if any(
        s["kind"] == "tv_volume"
        and live_tools.directed_volume(s["action"], trace) is None
        for s in changes
    ):
        return "direction"
    if any(n == "music" and (("query" in a) != ("kind" in a)) for n, a in calls):
        return "catalog"
    if len(calls) > 1 or calls[0][0] == "room_program":
        try:
            steps, _ = room_program.compile_calls(tools, calls)
            if any(s["kind"] == "viewing" for s in steps):
                av = room_program.local_intent(words, tools, steps)
                if steps[-1] is not av and re.search(r"\bthen\b", words, re.I):
                    return "speech"
        except room_program.Invalid as exc:
            return str(exc)
    return "accepted"


def variants(calls):
    """Use the real interpreter to render a truth table, including stale facts."""
    if not calls or calls[0][0] != "room_program":
        return []
    steps = calls[0][1]["steps"]
    keys = {room_program.PREDICATES[s["when"]][0] for s in steps if "when" in s}
    if not keys:
        return []
    rows = []
    for playback in (
        ("playing", "paused", "idle", "off", "unknown")
        if "playback" in keys
        else (None,)
    ):
        for lights in ("on", "off", "unknown") if "lights" in keys else (None,):
            facts = {
                k: v
                for k, v in {"playback": playback, "lights": lights}.items()
                if v is not None
            }
            try:
                selected = room_program.select(steps, facts)
                status = "selected" if selected else "skipped"
            except room_program.Invalid as exc:
                if str(exc) != "unavailable":
                    raise
                status, selected = "unavailable", []
            rows.append({"facts": facts, "result": status, "indices": selected})
    return rows


def contract(row, tools):
    calls = expected(row)
    check = supported(tools, calls, row.words)
    return dict(
        id=row.number,
        area=row.section,
        profile=row.profile,
        request=row.words,
        context=row.context,
        status=LABELS[row.status],
        detail=row.detail,
        check=check,
        scenarios=variants(calls),
        calls=[{"name": n, "arguments": a} for n, a in calls],
    )


def catalog():
    profiles = {p: tools_for(p) for p in ("cinema", "panel")}
    return [contract(g, profiles[g.profile]) for g in goals()]


def guide(data, scores, notes):
    """Render self-contained HTML. No samples, raw model text, paths or remote assets."""
    payload = json.dumps(
        {"items": data, "scores": scores, "notes": notes}, separators=(",", ":")
    )
    page = SOURCE.with_name("household_guide.html").read_text(encoding="utf-8")
    if page.count("__GUIDE_PAYLOAD__") != 1:
        raise ValueError("bad guide template")
    return page.replace("__GUIDE_PAYLOAD__", payload.replace("<", r"\u003c"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["list", "check", "show", "tools", "guide"])
    parser.add_argument("query", nargs="?", default="")
    parser.add_argument("--profile", choices=["cinema", "panel"], default="cinema")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if args.command == "tools":
        specs = tools_for(args.profile).specs
        print(
            json.dumps(specs, indent=2)
            if args.json
            else "\n".join(s["name"] + "  " + s["description"] for s in specs)
        )
        return
    data = catalog()
    if args.command == "guide":
        if __package__:
            from . import goal_review
        else:
            import goal_review
        scores = {}
        if args.query:
            path = Path(args.query)
            if not path.is_file() or path.stat().st_size > 2_000_000:
                parser.error("expected a small synthetic fixture")
            scores = goal_review.evaluate(json.loads(path.read_text(encoding="utf-8")))
        print(guide(data, scores, goal_review.NOTES))
        return
    if args.command == "check":
        failed = [
            item for item in data if item["check"] not in {"accepted", "no_effect"}
        ]
        print(
            json.dumps(
                dict(
                    count=len(data),
                    by_status=Counter(i["status"] for i in data),
                    incompatible=[(d["id"], d["check"]) for d in failed],
                ),
                indent=2,
            )
        )
        if failed:
            raise SystemExit(1)
        return
    if args.command == "show":
        if not args.query.isdigit() or int(args.query) >= len(data):
            parser.error("specify a listed request number")
        print(json.dumps(data[int(args.query)], ensure_ascii=False, indent=2))
        return
    query = args.query.casefold()
    chosen = [
        d
        for d in data
        if query in (d["area"] + " " + d["request"] + " " + d["detail"]).casefold()
    ]
    if args.json:
        print(json.dumps(chosen, ensure_ascii=False, indent=2))
    else:
        for item in chosen:
            print(f"{item['id']:3}  {item['status']:12}  {item['request']}")


if __name__ == "__main__":
    main()
