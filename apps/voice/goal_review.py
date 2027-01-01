"""Compare synthetic first tool proposals against the offline goal catalog.

Never execute submitted calls or include submitted text in the report. This is a
strict first-decision check, not a score of finished conversations or devices.
"""

from __future__ import annotations

import argparse
import copy
import json
import re
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

if __package__:
    from . import home_tools as ht, household_goals as goals, live_tools, room_program
else:
    import home_tools as ht
    import household_goals as goals
    import live_tools
    import room_program

NOTES = {
    "match": "The proposed action and arguments match the example after local checks.",
    "narrowed": "A local check bound an omitted or broad argument to the words spoken.",
    "direct": "Answered without a tool. Check the wording against the supplied context.",
    "inspect": "Started with a read. Later choices and the final answer were not tested.",
    "quiet": "Proposed no changes. The quality of the answer still needs review.",
    "blocked": "A proposed action is rejected by a local check. The eventual answer is unknown.",
    "mismatch": "Check the action, room, value, timing or other argument before trusting this request.",
    "unexpected": "Proposed a change where the example calls for restraint. Device acceptance was not tested.",
    "unknown": "No usable first decision was captured.",
}


def writes(calls):
    return any(
        ht.writes(n, a) and not (n == "stopwatch" and a.get("action") == "status")
        for n, a in calls
    )


def translated(tools, words, calls):
    """Apply only narrowing performed by the current bridge. Never perform IO."""
    trace = SimpleNamespace(
        data={"user": {"state": "complete", "source": "realtime", "text": words}}
    )
    steps = []
    if len(calls) > 1 or calls[0][0] == "room_program":
        if plan := room_program.movie_batch(tools, words, calls):
            return [("movie_night", plan)]
        choices, _ = room_program.compile_calls(tools, calls)
        if any(s["kind"] == "viewing" for s in choices):
            av = room_program.local_intent(words, tools, choices)
            if av is not choices[-1]:
                room_program.require(not re.search(r"\bthen\b", words, re.I))
                choices.remove(av)
                choices.append(av)
        for choice in choices:
            if choice["kind"] == "tv_volume":
                choice["action"] = live_tools.directed_volume(choice["action"], trace)
                room_program.require(choice["action"])
        return [("room_program", {"steps": choices})]
    for n, original in calls:
        a = copy.deepcopy(original)
        if (
            n == "television"
            and a["action"] == "wake"
            and tools.startup
            and a.get("room", "here").strip().casefold()
            in ("here", "this room", "current room", tools.area.casefold())
        ):
            room_program.require(a.keys() <= {"action", "room"})
            n, a = "viewing_session", {"action": "start", "source": "apple_tv"}
        if n == "viewing_session" and a["action"] != "status":
            effect = ht.viewing_effect(
                words,
                tools.area,
                a.get("source", "current"),
                panel=tools.panel,
                start=a["action"] == "start",
                transitions=tools.media_programs,
            )
            room_program.require(effect)
            a.update(effect)
        if n == "music":
            room_program.require(room_program.music_modifiers(words, a))
        if n == "movie_volume":
            room_program.require(ht.volume_preference(words, tools.area, a))
        if n == "exit_path":
            room_program.require(
                tools.exit_enabled and ht.path_request(words, tools.area) == a
            )
        if n == "room_lighting":
            a = ht.lighting_effect(words, tools.area, a)
            room_program.require(a)
        if n == "movie_night" and a.get("action") != "status":
            a = ht.bind_movie(words, tools.area, a)
            room_program.require(a)
        if n == "tv_volume":
            a["action"] = live_tools.directed_volume(a["action"], trace)
            room_program.require(a["action"])
        if (
            n == "home_status"
            and a.get("topic") == "climate"
            and "room" not in a
            and room_program.local_zone_question(words)
        ):
            a["room"] = "here"
        if n == "stopwatch":
            room_program.require(room_program.match_clock(words, a))
        if n == "timer":
            a = room_program.timer_scope(words, a)
            room_program.require(a)
        if n == "timer" and a["action"] in (
            "pause",
            "resume",
            "add",
            "subtract",
            "status",
            "cancel",
        ):
            label = room_program.named_countdown(words)
            if label:
                room_program.require(a.get("name", label).casefold() == label)
                a.setdefault("name", label)
        steps.append((n, a))
    return steps


def atoms(tools, calls, words):
    """Compare complete effects including targets. Only independent steps may commute."""
    effect = []
    local = tools.area.casefold()
    for name, args in calls:
        group = args.get("steps")
        for item in group or [args]:
            params = {
                k: (v.casefold().strip() if isinstance(v, str) else v)
                for k, v in item.items()
            }
            if group:
                kind = params.pop("kind")
                if kind == "viewing":
                    kind = "viewing_session"
                if args.get("preview") is True:
                    params["preview"] = True
            else:
                kind = name
            if kind in ("home_status", "home_history"):
                params.setdefault("room", "all")
            if (
                kind in ("television", "find_tv_app", "tv_volume", "music")
                or (kind == "video" and item.get("action") != "find")
                or (group and kind != "viewing_session")
            ):
                params.setdefault("room", "here")
            if params.get("room") == local:
                params["room"] = "here"
            if params.get("when") == "always":
                del params["when"]
            if kind == "tv_volume" and params["action"] in ("up", "down"):
                params.setdefault("value", 2)
            if kind == "television" and params.get("action") == "find_app":
                kind = "find_tv_app"
                del params["action"]
            if kind == "television" and "app" in params:
                params["app"] = params["app"].replace(" plus", "+")
            if kind == "viewing_session" and params.get("action") == "start":
                route = ht.viewing_effect(
                    words,
                    tools.area,
                    params.get("source", "current"),
                    panel=tools.panel,
                    start=True,
                    transitions=tools.media_programs,
                )
                if route and "_from" in route:
                    params.setdefault("_from", route["_from"])
            if (
                kind == "room_lighting"
                and params.keys() == {"action"}
                and params["action"] in ht.SCOPED_LIGHT_ACTIONS
            ):
                params = ht.lighting_effect(words, tools.area, params)
                room_program.require(params)
            if kind == "viewing_session" and params.get("action") == "end":
                params.setdefault("source", "current")
            effect.append((kind, json.dumps(params, sort_keys=True)))
    return (
        effect
        if re.search(r"\b(?:then|before|after)\b", words, re.I)
        else sorted(effect)
    )


def grade(row, raw, tools):
    expect = goals.expected(row)
    no_effect = not expect
    if (
        isinstance(raw, dict)
        and isinstance(raw.get("speech"), str)
        and raw["speech"].strip()
    ):
        return "quiet" if no_effect else "direct"
    if (
        not isinstance(raw, list)
        or not raw
        or len(raw) > 8
        or not all(
            isinstance(pair, (list, tuple))
            and len(pair) == 2
            and isinstance(pair[0], str)
            and isinstance(pair[1], dict)
            for pair in raw
        )
    ):
        return "unknown"
    asked = [(n, copy.deepcopy(a)) for n, a in raw]
    for n, a in asked:
        if n == "home_control" and isinstance(a.get("steps"), list):
            for step in a["steps"]:
                if isinstance(step, dict) and step.get("kind") in ("light", "speaker"):
                    step.setdefault("room", "here")
    if any(n not in {s["name"] for s in tools.specs} for n, _ in asked):
        return "blocked"
    try:
        # Concurrent reads are not a mutating program.
        if not writes(asked) and len(asked) > 1:
            return (
                "inspect"
                if all(
                    goals.supported(tools, [p], row.words) == "accepted" for p in asked
                )
                else "blocked"
            )
        if goals.supported(tools, asked, row.words) != "accepted":
            return "blocked"
        selected = translated(tools, row.words, asked)
        if no_effect:
            return "unexpected" if writes(selected) else "inspect"
        target = atoms(tools, expect, row.words)
        if atoms(tools, selected, row.words) == target:
            return "match" if atoms(tools, asked, row.words) == target else "narrowed"
        if not writes(selected) and writes(expect):
            return "inspect"
        if writes(selected) and not writes(expect):
            return "unexpected"
        return "mismatch"
    except (room_program.Invalid, ValueError, TypeError, KeyError):
        return "blocked"


def evaluate(samples):
    profiles = {n: goals.tools_for(n) for n in ("panel", "cinema")}
    rows = list(goals.goals())
    if not isinstance(samples, dict) or set(samples) - {str(r.number) for r in rows}:
        raise ValueError("Expected known decimal case IDs")
    return {
        str(r.number): grade(r, samples[str(r.number)], profiles[r.profile])
        for r in rows
        if str(r.number) in samples
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "samples",
        type=Path,
        help="JSON object keyed by case number (synthetic first decisions only)",
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if not args.samples.is_file() or args.samples.stat().st_size > 2_000_000:
        parser.error("expected a small local synthetic fixture")
    result = evaluate(json.loads(args.samples.read_text(encoding="utf-8")))
    if args.json:
        print(json.dumps(result))
    else:
        for entry, count in Counter(result.values()).most_common():
            print(f"{count:4}  {entry:12}  {NOTES[entry]}")


if __name__ == "__main__":
    main()
