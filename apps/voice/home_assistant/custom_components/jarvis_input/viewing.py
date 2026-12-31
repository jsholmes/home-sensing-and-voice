"""Opt-in local AV service shutdown. The controller owns every mechanical step."""

import asyncio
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


def load(folder, policy):
    path = folder / "viewing.json"
    if (
        path.is_symlink()
        or not path.is_file()
        or path.stat().st_mode & 0o077
        or path.stat().st_size > 2048
    ):
        raise ValueError("unsafe profile")
    p = Profile(**json.loads(path.read_bytes()))
    audio = policy.get("tv_audio")
    if (
        not isinstance(audio, tv_audio.Route)
        or not policy.get("savant")
        or policy.get("native_assist") is not True
        or policy.get("playback") is not True
        or policy.get("follow_device_area") is not True
        or not all(
            string(v) for v in (p.room, p.speaker, p.satellite, p.device, p.receiver)
        )
        or (p.room, p.device, p.receiver) != (audio.room, audio.device, audio.mac)
        or policy.get("apple_tvs", {}).get(p.room) != p.device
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


def enabled(policy, origin):
    p = policy.get("viewing")
    route = policy.get("tv_audio")
    return (
        isinstance(p, Profile)
        and isinstance(route, tv_audio.Route)
        and origin == (p.speaker, p.satellite, p.room)
        and (p.room, p.device, p.receiver) == (route.room, route.device, route.mac)
        and policy.get("apple_tvs", {}).get(p.room) == p.device
        and bool(policy.get("savant"))
        and policy.get("follow_device_area") is True
        and policy.get("native_assist") is True
        and policy.get("playback") is True
    )


def verify_input(raw, inputs, source):
    response = tv_audio.parse_xml(raw)
    if (
        response.tag != "rx"
        or [x.tag for x in response] != ["cmd"] * len(tv_audio.COMMANDS)
        or tv_audio.field(response[0], "zone1") != "ON"
    ):
        raise Refusal("unavailable")
    code, jack, label = inputs[source]
    if tv_audio.field(response[1], "zone1/source") != code:
        raise Refusal("other_input")
    labels = [
        (
            (entry.findtext("name") or "").strip(),
            (entry.findtext("rename") or "").strip().casefold(),
        )
        for entry in response[4].findall("functionrename/list")
    ]
    if [(a, b) for a, b in labels if a == jack or b == label.casefold()] != [
        (jack, label.casefold())
    ]:
        raise Refusal("other_input")


def signals(reply):
    if not isinstance(reply, dict) or not all(
        type(reply.get(k)) is bool for k in SIGNALS
    ):
        raise Refusal("unavailable")
    return {k: reply[k] for k in SIGNALS}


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


async def session(turn, args):
    house = turn.house
    policy = house.policy
    if not enabled(policy, turn.origin) or turn.origin != (
        policy.get("device_id"),
        policy.get("satellite_id"),
        house.here,
    ):
        raise Refusal("blocked")
    action, requested = args.get("action"), args.get("source", "current")
    if (
        set(args) - {"action", "source"}
        or action not in ("status", "end")
        or requested not in ("current", "game", *SOURCES)
        or (action == "end" and "source" not in args)
    ):
        raise Refusal("invalid")
    profile, route = policy["viewing"], policy["tv_audio"]
    request = {"action": "status", "room": "here"}
    binding = television.resolve(house, request)
    room, player, remote = binding
    if room != profile.room:
        raise Refusal("wrong_room")

    def check():
        turn.check()
        house.verify()
        if (
            not enabled(policy, turn.origin)
            or policy.get("viewing") != profile
            or policy.get("tv_audio") != route
            or house.here != room
            or turn.origin
            != (policy.get("device_id"), policy.get("satellite_id"), room)
            or television.resolve(house, request) != binding
        ):
            raise Refusal("changed")

    async def receiver(source):
        tv_audio.verify_identity(route, await tv_audio.http(route, tv_audio.DEVICE))
        raw = await tv_audio.http(route, tv_audio.STATUS, tv_audio.REQUEST)
        verify_input(raw, profile.inputs, source)
        check()

    info = {}
    attempted = False
    with house.reserve((player, remote, "receiver:" + route.mac, "viewing:" + room)):
        try:
            check()
            async with asyncio.timeout(5.65):
                snap = await savant.exchange(house, "view-status", check)
                check()
                observed = signals(snap)
                status = snap.get("status")
                if status == "off" and all(observed.values()):
                    return dict(status="ok", already=True, **observed)
                if status != "ready":
                    if status not in ("busy", "other_input", "changed", "unavailable"):
                        status = "unavailable"
                    return dict(status=status, **observed)
                source = snap.get("source")
                if (
                    source not in SOURCES
                    or source not in profile.inputs
                    or any(observed.values())
                ):
                    raise Refusal("changed")
                if (
                    requested != "current"
                    and requested != source
                    and not (requested == "game" and source in ("xbox", "ps5"))
                ):
                    raise Refusal("other_input")
                await receiver(source)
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
                # Only a static label from SOURCES crosses that boundary.
                check()
                attempted = True
                reply = await savant.exchange(house, "view-end " + source, check)
                check()
                after = signals(reply)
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
