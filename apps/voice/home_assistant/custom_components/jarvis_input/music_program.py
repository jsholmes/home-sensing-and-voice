"""A single bounded playback request with optional pre-volume and follow-on lighting."""

import asyncio
from dataclasses import replace

from . import light_memory, viewing
from .home_model import Refusal
from .household import Selection, key

OPTIONS = {"volume", "dim", "if_idle"}


def require(ok, reason="invalid"):
    if not ok:
        raise Refusal(reason)


def signature(choice, entry):
    """Ignore clock ticks but never follow a changed source, group or queue."""
    label, player = entry
    require(label == choice.zone and player is not None, "changed")
    a = player.attributes
    require(not a.get("restored") and a.get("group_members") == [choice.eid], "grouped")
    require(a.get("is_volume_muted") is False, "check_volume")
    return (
        label,
        player.state,
        *(
            a.get(k)
            for k in (
                "source",
                "media_content_id",
                "media_title",
                "queue_position",
                "queue_size",
                "shuffle",
                "repeat",
            )
        ),
    )


def lamps(turn):
    step, targets = light_memory.points(turn.house)
    wanted = {
        k: max(1, light_memory.level(p) - 5)
        for k, p in targets.items()
        if p.attrs.get("dimmable") and p.state == "on"
    }
    # Already dark is fine. Do not pretend a lit switch is a dimmer.
    require(wanted or all(p.state == "off" for p in targets.values()), "not_dimmable")
    if wanted:
        turn.house.compile(
            [
                replace(step, action="set", value=value, targets=(targets[k],))
                for k, value in wanted.items()
            ]
        )
    original = {k: light_memory.signature(turn.house, p) for k, p in targets.items()}
    return step, targets, wanted, original


async def handle(turn, args):
    """Preflight the identity, queue, route, service and every lamp before dispatch."""
    house, player = turn.house, turn.legacy
    options = OPTIONS.intersection(args)
    volume = args.get("volume")
    dim = args.get("dim", False)
    free = args.get("if_idle", False)
    require(options and args.get("action") == "play")
    require(all(args[k] is True for k in options - {"volume"}))
    require("volume" not in args or (type(volume) is int and 1 <= volume <= 50))
    policy = house.policy
    origin = (policy.get("device_id"), policy.get("satellite_id"), house.here)

    def check():
        turn.check()
        house.verify()
        require(
            turn.origin == origin
            and all(origin)
            and all(
                policy.get(k) is True
                for k in ("playback", "follow_device_area", "native_assist")
            ),
            "blocked",
        )
        if dim:
            light_memory.check(turn)

    check()
    base = {k: v for k, v in args.items() if k not in OPTIONS}
    choice = player.resolve("music", base)
    if not isinstance(choice, Selection):
        return choice
    eid = choice.eid
    require(choice.action in ("play", "resume"))
    require(
        house.hass.services.has_service("media_player", choice.service),
        "not_configured",
    )

    def speaker():
        check()
        require(policy.get("players", {}).get(eid) == choice.zone, "changed")
        points = [
            p for p in house.points({eid}) if p.eid == eid and p.kind == "speaker"
        ]
        require(len(points) == 1, "unavailable")
        p = points[0]
        require(
            p.allowed
            and p.identity
            and p.platform == "sonos"
            and p.room == choice.zone,
            "changed",
        )
        entry = player.players().get(eid)
        require(entry, "unavailable")
        stamp = signature(choice, entry)
        require(
            stamp[1] in ("paused", "idle", "stopped", "standby")
            and (not free or stamp[1] != "paused"),
            "occupied",
        )
        level = entry[1].attributes.get("volume_level")
        require(type(level) in (int, float) and 0 < level <= 0.5, "check_volume")
        return (p.identity, stamp), level

    before, initial = speaker()
    here = key(choice.zone).removesuffix(" room") == key(house.here).removesuffix(
        " room"
    )
    require(not dim or (here and key(base.get("room", "here")) == "here"), "wrong_room")

    # Do not let an apparent music operation retarget a commissioned theater.
    def theater():
        if not any(
            key(getattr(policy.get(k), "room", "")).removesuffix(" room")
            == key(choice.zone).removesuffix(" room")
            for k in ("viewing", "panel", "tv_audio")
        ):
            return None
        require(here, "check_viewing")
        return viewing.resources(turn)

    route = theater()
    before_lights = lamps(turn) if dim else None
    lamp_ids = [p.eid for p in before_lights[1].values()] if dim else []
    steps = commands = None
    if volume is not None:
        steps = house.prepare(
            [dict(kind="speaker", action="volume", room=choice.zone, value=volume)]
        )
        require(
            len(steps) == 1 and not steps[0].review and len(steps[0].targets) == 1,
            "need_review",
        )
        p = steps[0].targets[0]
        require((p.eid, p.identity) == (eid, before[0]), "changed")
        commands = [replace(c, intent=None, slots=None) for c in house.compile(steps)]

    def verify(expected):
        current, level = speaker()
        require(
            before == current and abs(level - expected) < 0.0001 and theater() == route,
            "changed",
        )
        if dim:
            require(lamps(turn)[3] == before_lights[3], "lights_changed")

    report = dict(playback="not_started", room=choice.zone)
    if dim:
        report["lights"] = "unchanged"
    if volume is not None:
        report["volume"] = "unchanged"
    attempted = False
    try:
        with house.reserve(lamp_ids + list(route[0] if route else ())):
            # The existing transport acquires this same speaker lock on entry.
            with house.reserve([eid]):
                if route:
                    result = await viewing.session(
                        turn,
                        {"action": "status"},
                        held=route,
                        probe=True,
                        expected="off",
                    )
                    require(result.get("_observed") == "off", "check_viewing")
                verify(initial)
                if volume is not None:
                    if abs(initial - volume / 100) >= 0.0001:
                        attempted = True
                        report["volume"] = "unconfirmed"
                        async with asyncio.timeout(1.7):
                            level = await house._dispatch(
                                turn.assist, steps, commands, check
                            )
                        require(level["status"] == "ok", "check_volume")
                    verify(volume / 100)
                    report["volume"] = volume
            # There is no scheduling point between releasing the speaker and
            # entering the ordinary one-shot transport's own reservation.
            attempted = True
            report["playback"] = "unconfirmed"
            result = await player.send(choice)
            report["playback"] = result["status"]
            if result["status"] != "ok":
                return dict(
                    status="partial" if volume is not None else result["status"],
                    **report,
                )
            if "selection" in result:
                report["selection"] = result["selection"]
            if dim:
                check()
                current = player.players().get(eid)
                require(
                    current and signature(choice, current)[1] == "playing", "changed"
                )
                step, targets, wanted, observed = lamps(turn)
                require(before_lights[3] == observed, "lights_changed")
                if wanted:
                    report["lights"] = "unconfirmed"
                    r = await light_memory.illuminate(
                        turn, step, targets, wanted, remote=True
                    )
                    require(r["status"] == "ok", "lights_unconfirmed")
                    report["lights"] = "dimmed"
                else:
                    report["lights"] = "already_dark"
            return dict(status="ok", **report)
    except Exception as exc:
        if not attempted:
            raise
        return dict(
            status="partial",
            reason=exc.data["status"] if isinstance(exc, Refusal) else "unconfirmed",
            **report,
        )
