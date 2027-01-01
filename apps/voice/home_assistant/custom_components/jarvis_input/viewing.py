"""Opt-in local AV service selection and shutdown. The controller owns every mechanical step."""

import asyncio
from contextlib import nullcontext
from dataclasses import dataclass
import json

from . import savant, television, tv_audio
from .home_model import Refusal, string

SOURCES = ("apple_tv", "ps5", "xbox")
SIGNALS = ("service_off", "projector_off", "stow_signals")


@dataclass(frozen=True)
class Profile:
    room: str
    speaker: str
    satellite: str
    device: str
    receiver: str
    inputs: dict
    startup: bool = False


PANEL_SOURCES = ("apple_tv", "switch")
PANEL_SIGNALS = ("service_off", "tv_off", "receiver_off")


@dataclass(frozen=True)
class Panel:
    """The separate fixed display service has no projector or receiver HTTP route."""

    room: str
    speaker: str
    satellite: str
    device: str


def _read(folder, name):
    path = folder / name
    if (
        path.is_symlink()
        or not path.is_file()
        or path.stat().st_mode & 0o077
        or path.stat().st_size > 2048
    ):
        raise ValueError("unsafe profile")
    return json.loads(path.read_bytes())


def _paired(policy, p):
    return (
        bool(policy.get("savant"))
        and policy.get("native_assist") is True
        and policy.get("playback") is True
        and policy.get("follow_device_area") is True
        and all(string(v) for v in (p.room, p.speaker, p.satellite, p.device))
        and policy.get("apple_tvs", {}).get(p.room) == p.device
    )


def _distinct(a, b):
    return (
        all(getattr(a, k) != getattr(b, k) for k in ("speaker", "satellite", "device"))
        and a.room.strip().casefold() != b.room.strip().casefold()
    )


def load_panel(folder, policy):
    p = Panel(**_read(folder, "panel.json"))
    other = policy.get("viewing")
    if (
        not _paired(policy, p)
        or not p.satellite.startswith("assist_satellite.")
        or (other is not None and not _distinct(p, other))
        or getattr(policy.get("tv_audio"), "room", None) == p.room
    ):
        raise ValueError("invalid display profile")
    return p


def load(folder, policy):
    p = Profile(**_read(folder, "viewing.json"))
    audio = policy.get("tv_audio")
    if (
        not isinstance(audio, tv_audio.Route)
        or not _paired(policy, p)
        or type(p.startup) is not bool
        or not string(p.receiver)
        or (p.room, p.device, p.receiver) != (audio.room, audio.device, audio.mac)
        or not isinstance(p.inputs, dict)
        or not p.inputs
        or set(p.inputs) - set(SOURCES)
    ):
        raise ValueError("invalid viewing profile")
    for triplet in p.inputs.values():
        if (
            not isinstance(triplet, list)
            or len(triplet) != 3
            or not all(map(string, triplet))
        ):
            raise ValueError("invalid input")
    for values in zip(*p.inputs.values(), strict=True):
        if len({v.strip().casefold() for v in values}) != len(values):
            raise ValueError("ambiguous input")
    return p


def version(policy, origin):
    """One exact origin opts into either the projection or fixed-display protocol."""
    p, fixed = policy.get("viewing"), policy.get("panel")
    route = policy.get("tv_audio")
    if isinstance(p, Profile) and isinstance(fixed, Panel) and not _distinct(p, fixed):
        return None
    if (
        isinstance(p, Profile)
        and _paired(policy, p)
        and isinstance(route, tv_audio.Route)
        and (p.room, p.device, p.receiver) == (route.room, route.device, route.mac)
        and origin == (p.speaker, p.satellite, p.room)
    ):
        return 3 if p.startup is True else 1
    if (
        isinstance(fixed, Panel)
        and _paired(policy, fixed)
        and getattr(route, "room", None) != fixed.room
        and origin == (fixed.speaker, fixed.satellite, fixed.room)
    ):
        return 2
    return None


def enabled(policy, origin):
    return version(policy, origin) is not None


def verify_input(raw, inputs, source, target=None):
    response = tv_audio.parse_xml(raw)
    if (
        response.tag != "rx"
        or [x.tag for x in response] != ["cmd"] * len(tv_audio.COMMANDS)
        or tv_audio.field(response[0], "zone1") != ("OFF" if source == "off" else "ON")
    ):
        raise Refusal("unavailable")
    if (
        source != "off"
        and tv_audio.field(response[1], "zone1/source") != inputs[source][0]
    ):
        raise Refusal("other_input")
    labels = [
        (
            (entry.findtext("name") or "").strip(),
            (entry.findtext("rename") or "").strip().casefold(),
        )
        for entry in response[4].findall("functionrename/list")
    ]
    # Standby retains the previous HDMI name. Check the destination label
    # independently, including when switching away from another active input.
    for key in {source, target} - {None, "off"}:
        _, jack, label = inputs[key]
        if [(a, b) for a, b in labels if a == jack or b == label.casefold()] != [
            (jack, label.casefold())
        ]:
            raise Refusal("other_input")


def signals(reply, panel_room=None):
    keys = PANEL_SIGNALS if panel_room else SIGNALS
    if not isinstance(reply, dict) or not all(type(reply.get(k)) is bool for k in keys):
        raise Refusal("unavailable")
    if panel_room and reply.get("area") != panel_room:
        raise Refusal("changed")
    # Keep controller identity and room labels local.
    return {k: reply[k] for k in keys}


def playback_state(house, player):
    state = house.hass.states.get(player)
    if not state or state.attributes.get("restored"):
        return "unavailable"
    return (
        state.state
        if state.state in ("playing", "paused", "idle", "off", "buffering")
        else "unavailable"
    )


async def pause_if_playing(turn, player, remote, check):
    # A discrete pause is safe if the state races. Never toggle or wake the player.
    house = turn.house
    initial = playback_state(house, player)
    if initial not in ("playing", "buffering"):
        return initial
    control = house.hass.states.get(remote)
    if (
        not control
        or control.state != "on"
        or control.attributes.get("restored")
        or not house.hass.services.has_service("media_player", "media_pause")
    ):
        return "unavailable"
    check()
    try:
        async with asyncio.timeout(1.15):
            await house.hass.services.async_call(
                "media_player",
                "media_pause",
                {"entity_id": player},
                blocking=True,
                context=turn.assist.context.context,
            )
            for _ in range(7):
                now = playback_state(house, player)
                if now in ("paused", "idle", "off"):
                    return now
                await asyncio.sleep(0.08)
    except Exception:
        # The main request is to end viewing. Revalidate before that distinct step.
        pass
    return "unconfirmed"


def resources(turn):
    house = turn.house
    policy = house.policy
    protocol = version(policy, turn.origin)
    if not protocol:
        raise Refusal("blocked")
    fixed = protocol == 2
    profile = policy["panel" if fixed else "viewing"]
    route = None if fixed else policy["tv_audio"]
    room, player, remote = television.resolve(
        house, {"action": "status", "room": "here"}
    )
    if room != profile.room:
        raise Refusal("wrong_room")
    keys = (player, remote, "viewing:" + room)
    if not fixed:
        keys += ("receiver:" + route.mac,)
    return (keys, profile, route, protocol)


async def session(turn, args, *, held=None, probe=False, expected=None):
    house = turn.house
    policy = house.policy
    protocol = version(policy, turn.origin)
    if not protocol or turn.origin != (
        policy.get("device_id"),
        policy.get("satellite_id"),
        house.here,
    ):
        raise Refusal("blocked")
    panel = protocol == 2
    field = "panel" if panel else "viewing"
    stem = "panel" if panel else "view"
    sources = PANEL_SOURCES if panel else SOURCES
    action, requested = args.get("action"), args.get("source", "current")
    if (
        set(args) - {"action", "source", "_from"}
        or (
            "_from" in args
            and (
                action != "start"
                or args["_from"] not in SOURCES
                or args["_from"] == requested
            )
        )
        or action not in ("status", "end", "start")
        or (
            action == "start"
            and (
                protocol != 3
                or requested not in SOURCES
                or requested not in policy[field].inputs
            )
        )
        or requested not in ("current", "game", *sources)
        or (action == "end" and "source" not in args)
    ):
        raise Refusal("invalid")
    profile = policy[field]
    route = None if panel else policy["tv_audio"]
    request = {"action": "status", "room": "here"}
    binding = television.resolve(house, request)
    room, player, remote = binding
    if room != profile.room:
        raise Refusal("wrong_room")

    def check():
        turn.check()
        house.verify()
        if (
            version(policy, turn.origin) != protocol
            or policy.get(field) != profile
            or (not panel and policy.get("tv_audio") != route)
            or house.here != room
            or turn.origin
            != (policy.get("device_id"), policy.get("satellite_id"), room)
            or television.resolve(house, request) != binding
        ):
            raise Refusal("changed")

    async def receiver(source):
        if panel:
            # The fixed controller checks its own AVR and HDMI route under lock.
            return
        tv_audio.verify_identity(route, await tv_audio.http(route, tv_audio.DEVICE))
        raw = await tv_audio.http(route, tv_audio.STATUS, tv_audio.REQUEST)
        verify_input(
            raw, profile.inputs, source, requested if action == "start" else None
        )
        check()

    info = {}
    attempted = False
    targets = (player, remote, "viewing:" + room)
    if not panel:
        targets += ("receiver:" + route.mac,)
    if held is not None and (
        held != (targets, profile, route, protocol) or not set(targets) <= house.busy
    ):
        raise Refusal("changed")
    with house.reserve(targets) if held is None else nullcontext():
        try:
            check()
            async with asyncio.timeout(5.65):
                snap = await savant.exchange(house, stem + "-status", check)
                check()
                observed = signals(snap, room if panel else None)
                status = snap.get("status")
                if action == "start":
                    if status == "off" and all(observed.values()):
                        previous = "off"
                    elif (
                        status == "ready"
                        and not any(observed.values())
                        and snap.get("source") in profile.inputs
                    ):
                        previous = snap["source"]
                    else:
                        reason = (
                            status
                            if status in ("other_input", "busy", "unavailable")
                            else "changed"
                        )
                        return dict(status=reason, dispatched=False, **observed)
                    if "_from" in args and args["_from"] != previous:
                        return dict(status="changed", dispatched=False)
                    if expected is not None and expected != previous:
                        raise Refusal("changed")
                    await receiver(previous)
                    if probe:
                        return dict(status="ok", _observed=previous)
                    info.update(source=requested, selected=False)
                    if previous == requested:
                        # A discrete player wake is useful only if the complete
                        # viewing route is already verified and the player sleeps.
                        if (
                            requested == "apple_tv"
                            and playback_state(house, player) == "off"
                        ):
                            control = house.hass.states.get(remote)
                            if (
                                not control
                                or control.state != "on"
                                or control.attributes.get("restored")
                                or not house.hass.services.has_service(
                                    "remote", "send_command"
                                )
                            ):
                                return dict(
                                    status="unavailable", dispatched=False, **info
                                )
                            check()
                            attempted = True
                            await house.hass.services.async_call(
                                "remote",
                                "send_command",
                                {"entity_id": remote, "command": ["wakeup"]},
                                blocking=True,
                                context=turn.assist.context.context,
                            )
                            check()
                            return dict(
                                status="sent",
                                player_wake=True,
                                source=requested,
                                selected=True,
                                **observed,
                            )
                        return dict(
                            status="ok",
                            already=True,
                            selected=True,
                            source=requested,
                            **observed,
                        )
                    # The caller cannot choose the previous service. The guard
                    # checks it twice and owns the sole service transition.
                    check()
                    attempted = True
                    reply = await savant.exchange(
                        house, f"view-start {requested} {previous}", check
                    )
                    check()
                    outcome = reply.get("status")
                    if outcome in ("changed", "other_input", "busy", "unavailable"):
                        return dict(status=outcome, dispatched=False, **info)
                    after = signals(reply)
                    if reply.get("source") != requested or outcome not in (
                        "started",
                        "sent",
                    ):
                        return dict(status="unconfirmed", **info)
                    if outcome == "started" and not any(after.values()):
                        await receiver(requested)
                        return dict(
                            status="ok", selected=True, source=requested, **after
                        )
                    # Warm-up normally outlasts the voice turn. A sent receipt
                    # is not proof of physical position, boot or picture.
                    return dict(status="sent", **info, **after)
                if status == "off" and all(observed.values()):
                    if expected is not None and expected != "off":
                        raise Refusal("changed")
                    if probe:
                        return dict(status="ok", _observed="off")
                    return dict(status="ok", already=True, **observed)
                if status != "ready":
                    if status not in ("busy", "other_input", "changed", "unavailable"):
                        status = "unavailable"
                    return dict(status=status, **observed)
                source = snap.get("source")
                if (
                    source not in sources
                    or (not panel and source not in profile.inputs)
                    or any(observed.values())
                ):
                    raise Refusal("changed")
                if (
                    requested != "current"
                    and requested != source
                    and not (
                        requested == "game" and source in ("xbox", "ps5", "switch")
                    )
                ):
                    raise Refusal("other_input")
                if expected is not None and expected != source:
                    raise Refusal("changed")
                await receiver(source)
                if probe:
                    return dict(status="ok", _observed=source)
                info["source"] = source
                if action == "status":
                    return dict(status="ok", **info, **observed)
                if source == "apple_tv":
                    info["playback"] = await pause_if_playing(
                        turn, player, remote, check
                    )
                    check()
                    await receiver(source)
                # The forced command rechecks the live route inside its own lock.
                # Only a fixed command and an approved source cross that boundary.
                check()
                attempted = True
                reply = await savant.exchange(house, stem + "-end " + source, check)
                check()
                after = signals(reply, room if panel else None)
                outcome = reply.get("status")
                if outcome in ("changed", "other_input", "busy", "unavailable"):
                    return dict(status=outcome, dispatched=False, **after, **info)
                if reply.get("source") != source or outcome != "sent":
                    return dict(status="unconfirmed", **info)
                return dict(status="sent", **after, **info)
        except Refusal as exc:
            if not attempted:
                return {**info, **exc.data, "dispatched": False}
        except Exception:
            if not attempted:
                return dict(status="unavailable", dispatched=False, **info)
        return dict(status="unconfirmed", **info)
