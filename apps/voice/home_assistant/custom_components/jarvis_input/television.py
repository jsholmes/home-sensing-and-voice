"""A private room-to-device allowlist for paired Apple TVs. Never accept URLs or raw keys."""

import asyncio
import hashlib
import json
import math
from datetime import datetime, timezone
import re
import unicodedata
from dataclasses import dataclass

from . import video
from .home_model import HERE, OFFLINE, WORLD, Refusal, normalize, string


def entities(hass, device_id, room):
    from homeassistant.helpers import area_registry as ar
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    device = dr.async_get(hass).async_get(device_id)
    if not device or device.disabled_by:
        raise Refusal("unavailable")
    areas = ar.async_get(hass)
    registry = er.async_get(hass)
    found = {}
    configs = set()
    for entry in er.async_entries_for_device(registry, device_id):
        domain = entry.entity_id.partition(".")[0]
        if domain not in ("remote", "media_player") or entry.platform != "apple_tv":
            continue
        if domain in found:
            raise Refusal("ambiguous")
        area_id = entry.area_id or device.area_id
        area = areas.async_get_area(area_id) if area_id else None
        if entry.disabled_by or not area or normalize(area.name) != normalize(room):
            raise Refusal("unavailable")
        found[domain] = entry.entity_id
        configs.add(entry.config_entry_id)
    if len(found) != 2 or len(configs) != 1 or None in configs:
        raise Refusal("unavailable")
    return found["media_player"], found["remote"]


def app_key(name):
    text = unicodedata.normalize("NFKC", name).casefold().replace("+", " plus ")
    return "".join(c for c in text if c.isalnum())


def resolve_app(request, sources):
    if not string(request) or re.search(r"[:/\\]", request):
        raise Refusal("invalid")
    if not isinstance(sources, (list, tuple)) or not sources:
        raise Refusal("catalog_unavailable")
    matches = [
        s
        for s in sources
        if string(s)
        and (
            app_key(s) == app_key(request)
            or (video.matches("HBO Max", request) and video.matches("HBO Max", s))
        )
    ]
    if len(matches) != 1:
        raise Refusal("ambiguous" if matches else "not_found")
    return matches[0]


def resolve(house, args):
    action, room = args.get("action"), args.get("room")
    if action not in (
        "status",
        "pause",
        "resume",
        "skip_forward",
        "skip_backward",
        "wake",
        "open_app",
        "find_app",
        "open_store",
        "video_apps",
        "show_search",
        "launch_title",
    ):
        raise Refusal("invalid")
    expected = {"room", "action"}
    reusable = (
        action in ("pause", "resume", "open_app")
        and house.policy.get("follow_device_area") is True
    )
    if reusable and "_expect" in args:
        expected.add("_expect")
    if action in ("open_app", "find_app"):
        expected.add("app")
    elif action == "show_search":
        expected.add("query")
    elif action == "launch_title":
        expected.update(("app", "path", "title", "year"))
    if (
        action in {"show_search", "launch_title", "video_apps"}
        and house.policy.get("video_enabled") is not True
    ):
        raise Refusal("not_configured")
    if house.policy.get("follow_device_area") is True and string(room):
        from .home_graph import canonical

        if normalize(room) in HERE:
            room = house.here
            if not room:
                raise Refusal("need_room")
        room = canonical(room, house.aliases)
    if args.keys() != expected or not string(room) or normalize(room) in HERE | WORLD:
        raise Refusal("invalid")
    devices = house.policy.get("apple_tvs", {})
    matches = [key for key in devices if normalize(key) == normalize(room)]
    if len(matches) != 1 or house.policy.get("playback") is not True:
        raise Refusal("not_configured")
    target = matches[0]
    hass = house.hass
    player_id, remote_id = entities(hass, devices[target], target)
    return target, player_id, remote_id


@dataclass(frozen=True)
class Transport:
    """One existing playback session. Its identity stays in HA memory."""

    room: str
    player: str
    remote: str
    device: str
    action: str
    state: str
    app: str | None
    content: str | None

    @property
    def keys(self):
        return self.player, self.remote

    async def run(self, house, context, check):
        args = {"room": self.room, "action": self.action}
        if prepare_transport(house, args) != self:
            raise Refusal("changed")
        result = await _reserved(
            house, args, context, check, self.room, self.player, self.remote
        )
        if result.get("status") == "ok":
            try:
                current = prepare_transport(house, args)
            except Refusal:
                return {"status": "unconfirmed"}
            if (
                current.device != self.device
                or current.keys != self.keys
                or current.room != self.room
                or current.state != transport_command(self.action)[1]
                or self.app
                and current.app != self.app
                or self.content
                and current.content != self.content
            ):
                return {"status": "unconfirmed"}
        return result


@dataclass(frozen=True)
class AppLaunch:
    room: str
    player: str
    remote: str
    device: str
    state: str
    app: str | None
    content: str | None
    requested: str
    installed: str

    @property
    def keys(self):
        return self.player, self.remote

    async def run(self, house, context, check):
        args = {"room": self.room, "action": "open_app", "app": self.requested}
        if prepare_app(house, args) != self:
            raise Refusal("changed")
        result = await _reserved(
            house, args, context, check, self.room, self.player, self.remote
        )
        if result.get("status") == "ok":
            try:
                now = prepare_app(house, args)
            except Refusal:
                return {"status": "unconfirmed"}
            if (now.device, now.keys, now.room, now.app, now.installed) != (
                self.device,
                self.keys,
                self.room,
                self.installed,
                self.installed,
            ):
                return {"status": "unconfirmed"}
            result["verified_app"] = True
        return result


def prepare_app(house, args):
    """Authorize one exact installed source. Never open the store as a fallback."""
    if set(args) != {"action", "room", "app"} or args["action"] != "open_app":
        raise Refusal("invalid")
    room, player, remote = resolve(house, args)
    current = house.hass.states.get(player)
    control = house.hass.states.get(remote)
    if (
        not current
        or current.state
        not in ("idle", "playing", "paused", "buffering", "on", "standby")
        or current.attributes.get("restored")
        or not control
        or control.state != "on"
        or control.attributes.get("restored")
    ):
        raise Refusal("unavailable")
    attrs = current.attributes
    installed = resolve_app(args["app"], attrs.get("source_list"))
    if app_key(installed) == "appstore":
        raise Refusal("separate_request")
    if attrs.get("app_name") != installed and not house.hass.services.has_service(
        "media_player", "select_source"
    ):
        raise Refusal("not_configured")
    return AppLaunch(
        room,
        player,
        remote,
        house.policy["apple_tvs"][room],
        current.state,
        attrs.get("app_name"),
        attrs.get("media_content_id") or attrs.get("media_title"),
        args["app"],
        installed,
    )


def prepare_transport(house, args):
    """Only explicit pause/resume on an already active or paused Apple TV."""
    if (
        not isinstance(args, dict)
        or set(args) != {"room", "action"}
        or args["action"] not in ("pause", "resume")
    ):
        raise Refusal("invalid")
    room, player_id, remote_id = resolve(house, args)
    player = house.hass.states.get(player_id)
    remote = house.hass.states.get(remote_id)
    if (
        not player
        or player.state not in ("playing", "paused")
        or player.attributes.get("restored")
        or not remote
        or remote.state != "on"
        or remote.attributes.get("restored")
    ):
        raise Refusal("unavailable")
    service, desired = transport_command(args["action"])
    if player.state != desired and not house.hass.services.has_service(
        "media_player", service
    ):
        raise Refusal("not_configured")
    attrs = player.attributes
    return Transport(
        room,
        player_id,
        remote_id,
        house.policy["apple_tvs"][room],
        args["action"],
        player.state,
        attrs.get("app_name"),
        attrs.get("media_content_id") or attrs.get("media_title"),
    )


def tv_binding(target, device, player_id, remote_id, action, source=None):
    target_data = (target, device, player_id, remote_id, action, source)
    return hashlib.sha256(
        json.dumps(target_data, separators=(",", ":")).encode()
    ).hexdigest()


def transport_command(action):
    return ("media_pause", "paused") if action == "pause" else ("media_play", "playing")


def progress(player, now):
    """Numeric timeline only. Never share a private title or guess from an old position."""
    attrs = player.attributes
    if player.state not in ("playing", "paused"):
        return {}
    duration = attrs.get("media_duration")
    position = attrs.get("media_position")
    if not all(
        type(v) in (float, int) and 0 <= v <= 86400 and math.isfinite(v)
        for v in (duration, position)
    ):
        return {}
    if not duration or position > duration:
        return {}
    if player.state == "playing":
        stamp = attrs.get("media_position_updated_at")
        if not isinstance(stamp, datetime) or stamp.tzinfo is None:
            return {}
        age = (now - stamp).total_seconds()
        if age < 0 or age > 120 or position + age > duration:
            return {}
        position += age
    return {
        "elapsed_seconds": round(position),
        "remaining_seconds": round(duration - position),
        "duration_seconds": round(duration),
        "estimated": player.state == "playing",
    }


# HA's MediaPlayerEntityFeature.SEEK and NEXT_TRACK. Keep these bit values
# available to offline tests that do not install Home Assistant.
SEEK = 2
NEXT_TRACK = 32
READBACK = 3.4


def time_target(args):
    """Validate untrusted numeric slots separately on the adapter."""
    action = args.get("action")
    if action in ("restart", "next_episode"):
        if set(args) == {"action"}:
            return action, 0
    elif (
        action in ("back", "forward", "jump")
        and set(args) == {"action", "seconds"}
        and type(args["seconds"]) is int
        and 1 <= args["seconds"] < 86400
    ):
        return action, args["seconds"]
    raise Refusal("invalid")


def episode(attrs):
    def number(key):
        n = attrs.get(key)
        if type(n) not in (int, str) or not re.fullmatch(r"[0-9]{1,4}", str(n)):
            return None
        return int(n)

    season, part = number("media_season"), number("media_episode")
    title = attrs.get("media_series_title")
    if season is None or not part or not string(title):
        raise Refusal("unknown_episode")
    return title, season, part


def position_stamp(player, now):
    tick = player.attributes.get("media_position_updated_at")
    if (
        not isinstance(tick, datetime)
        or tick.tzinfo is None
        or not 0 <= (now - tick).total_seconds() <= 120
    ):
        raise Refusal("position_unavailable")
    return tick


def observed_position(player, now):
    tick = position_stamp(player, now)
    point = progress(player, now)
    if not point:
        raise Refusal("position_unavailable")
    return point["elapsed_seconds"], point["duration_seconds"], tick


def program_id(player):
    a = player.attributes
    if not string(a.get("app_name")) or not (
        string(a.get("media_title")) or string(a.get("media_content_id"))
    ):
        raise Refusal("unknown_content")
    # Only an equality check in this process. Never send titles, series or IDs.
    return tuple(
        a.get(key)
        for key in (
            "app_name",
            "media_content_id",
            "media_title",
            "media_series_title",
            "media_season",
            "media_episode",
            "media_duration",
        )
    )


async def position(turn, args):
    """Seek once on an active player and distinguish sending from confirmation."""
    from . import cinema, savant, tv_audio, viewing

    action, seconds = time_target(args)
    house = turn.house
    held = viewing.resources(turn)
    keys, profile, route, version = held
    player, remote = keys[:2]
    room = profile.room
    if (
        not house.here
        or room != house.here
        or house.policy.get("follow_device_area") is not True
        or turn.origin
        != (house.policy.get("device_id"), house.policy.get("satellite_id"), room)
    ):
        raise Refusal("wrong_room")
    hass = house.hass

    def check():
        turn.check()
        house.verify()
        if viewing.resources(turn) != held or house.here != room:
            raise Refusal("changed")

    def read():
        check()
        current = hass.states.get(player)
        peer = hass.states.get(remote)
        if (
            not current
            or current.state not in ("playing", "paused")
            or current.attributes.get("restored")
            or not peer
            or peer.state != "on"
            or peer.attributes.get("restored")
        ):
            raise Refusal("no_playback")
        return current

    async def source():
        if version == 2:
            reply = await savant.exchange(house, "panel-status", check)
            if (
                reply.get("status") != "ready"
                or reply.get("source") != "apple_tv"
                or any(viewing.signals(reply, room).values())
            ):
                raise Refusal("other_input")
        else:
            if (
                cinema.active(await savant.exchange(house, "view-status", check))
                != "apple_tv"
            ):
                raise Refusal("other_input")
            tv_audio.verify_identity(route, await tv_audio.http(route, tv_audio.DEVICE))
            await tv_audio.read(route)
        check()

    sent = False
    with house.reserve(keys):
        try:
            async with asyncio.timeout(5.6):
                initial = read()
                initial_state = initial.state
                before = initial.attributes.get("media_position")
                tick = position_stamp(initial, datetime.now(timezone.utc))
                identity = program_id(initial)
                series = action == "next_episode"
                feature = NEXT_TRACK if series else SEEK
                service = "media_next_track" if series else "media_seek"
                flags = initial.attributes.get("supported_features")
                if (
                    not isinstance(flags, int)
                    or isinstance(flags, bool)
                    or flags < 0
                    or not flags & feature
                    or not hass.services.has_service("media_player", service)
                ):
                    raise Refusal("not_supported")
                if series:
                    show, season, part = episode(initial.attributes)
                else:
                    observed_position(initial, datetime.now(timezone.utc))
                await source()
                current = read()
                if (
                    current.state != initial_state
                    or program_id(current) != identity
                    or current.attributes.get("supported_features") != flags
                    or current.attributes.get("media_position_updated_at") != tick
                    or current.attributes.get("media_position") != before
                ):
                    raise Refusal("changed")
                data = {"entity_id": player}
                issued = datetime.now(timezone.utc)
                position_stamp(current, issued)
                if not series:
                    origin, duration, tick = observed_position(current, issued)
                    desired = {
                        "jump": seconds,
                        "back": origin - seconds,
                        "forward": origin + seconds,
                        "restart": 0,
                    }[action]
                    if not 0 <= desired < duration:
                        raise Refusal("outside_program", duration_seconds=duration)
                    if desired == origin:
                        return dict(
                            status="ok",
                            already=True,
                            confirmed=True,
                            position_seconds=origin,
                        )
                    data["seek_position"] = desired
                check()
                sent = True
                await hass.services.async_call(
                    "media_player",
                    service,
                    data,
                    blocking=True,
                    context=turn.assist.context.context,
                )
                async with asyncio.timeout(READBACK):
                    while True:
                        check()
                        peer = hass.states.get(remote)
                        if (
                            not peer
                            or peer.state != "on"
                            or peer.attributes.get("restored")
                        ):
                            break
                        after = hass.states.get(player)
                        if (
                            not after
                            or after.attributes.get("restored")
                            or after.state not in ("playing", "paused", "buffering")
                        ):
                            break
                        if after.state != "buffering":
                            if series:
                                if after.attributes.get("app_name") != identity[0]:
                                    break
                                following = episode(after.attributes)
                                if (
                                    following == (show, season, part + 1)
                                    and after.state == "playing"
                                ):
                                    stamp = position_stamp(
                                        after, datetime.now(timezone.utc)
                                    )
                                    if (
                                        stamp > tick
                                        and stamp >= issued
                                        and program_id(after)[:3] != identity[:3]
                                    ):
                                        return dict(
                                            status="ok", confirmed=True, advanced=True
                                        )
                                elif following != (show, season, part):
                                    break
                            else:
                                if (
                                    program_id(after) != identity
                                    or after.state != initial_state
                                ):
                                    break
                                now = datetime.now(timezone.utc)
                                pos, _, stamp = observed_position(after, now)
                                # A seek may take effect anywhere between dispatch
                                # and the new player sample. Test the raw sample at
                                # its own timestamp, independent of polling delay.
                                sample = after.attributes["media_position"]
                                running = after.state == "playing"
                                window = (
                                    (stamp - issued).total_seconds() if running else 0
                                )
                                natural = before + (
                                    (stamp - tick).total_seconds() if running else 0
                                )
                                if (
                                    stamp > tick
                                    and stamp >= issued
                                    and desired - 0.55
                                    <= sample
                                    <= desired + window + 0.55
                                    and abs(sample - natural) > 0.55
                                ):
                                    return dict(
                                        status="ok",
                                        confirmed=True,
                                        position_seconds=pos,
                                    )
                        await asyncio.sleep(0.12)
        except Refusal:
            if not sent:
                raise
        except Exception:
            if not sent:
                raise Refusal("unavailable") from None
    return {"status": "unconfirmed"}


async def television(house, args, context, check):
    target, player_id, remote_id = resolve(house, args)
    with house.reserve((player_id, remote_id)):
        return await _reserved(
            house, args, context, check, target, player_id, remote_id
        )


async def _reserved(house, args, context, check, target, player_id, remote_id):
    hass = house.hass
    action = args["action"]
    devices = house.policy["apple_tvs"]
    reusable = (
        action in ("pause", "resume", "open_app")
        and house.policy.get("follow_device_area") is True
    )
    player = hass.states.get(player_id)
    remote = hass.states.get(remote_id)
    if not player or player.state in OFFLINE or player.attributes.get("restored"):
        raise Refusal("unavailable")
    if action == "status":
        result = {"status": "ok", "room": target, "state": player.state}
        result.update(progress(player, datetime.now(timezone.utc)))
        if string(app := player.attributes.get("app_name")):
            result["app"] = app
        return result
    if (
        not remote
        or remote.state != "on"
        or remote.attributes.get("restored")
        or (player.state == "off" and action not in ("wake", "video_apps"))
    ):
        raise Refusal("unavailable")
    if action in ("find_app", "open_store", "open_app"):
        sources = player.attributes.get("source_list")
        try:
            store = resolve_app("App Store", sources)
        except Refusal:
            store = None
        if action == "find_app":
            try:
                app = resolve_app(args["app"], sources)
            except Refusal as e:
                if e.data["status"] != "not_found":
                    raise
                app = None
            return {
                "status": "ok",
                "installed": app is not None,
                "store_available": store is not None,
            }
        if action == "open_store":
            if store is None:
                raise Refusal("not_found")
            action, args = "open_app", dict(args, action="open_app", app=store)
    if action == "video_apps":
        sources = player.attributes.get("source_list")
        if not isinstance(sources, (list, tuple)) or not sources:
            raise Refusal("catalog_unavailable")
        return {
            "status": "ok",
            "apps": [
                app
                for app in video.ROUTES
                if sum(video.matches(app, s) for s in sources) == 1
            ],
        }
    if action == "show_search":
        return await video.search(house, player_id, args["query"], context, check)
    if action == "launch_title":
        binding = (target, player_id, remote_id)
        initial = devices.get(target)

        def verify_title():
            check()
            current = hass.states.get(remote_id)
            if (
                not initial
                or house.policy["apple_tvs"].get(target) != initial
                or resolve(house, args) != binding
                or not current
                or current.state != "on"
                or current.attributes.get("restored")
            ):
                raise Refusal("changed")

        return await video.launch(house, player_id, args, context, verify_title)
    domain, data = "media_player", {"entity_id": player_id}
    if action == "open_app":
        service = "select_source"
        try:
            data["source"] = resolve_app(args["app"], sources)
        except Refusal as exc:
            if exc.data["status"] == "not_found":
                return {"status": "not_found", "store_available": store is not None}
            raise

        def confirmed(state):
            return state.attributes.get("app_name") == data["source"]
    elif action in ("wake", "skip_forward", "skip_backward"):
        domain, service = "remote", "send_command"
        # The remote's on/off state is the control connection. Only the
        # dedicated wake key requests physical power. No playback fallback.
        key = "wakeup" if action == "wake" else action
        data = {"entity_id": remote_id, "command": [key]}
        confirmed = None
    else:
        service, desired = transport_command(action)

        def confirmed(state):
            return state.state == desired

    receipt = {"status": "ok"}
    if reusable:
        # Resolve the allowlist, area, installed source and remote afresh
        # even for a no-op. A replacement set must not inherit a shortcut.
        stamp = tv_binding(
            target, devices[target], player_id, remote_id, action, data.get("source")
        )
        if "_expect" in args and args["_expect"] != stamp:
            raise Refusal("changed")
        receipt.update(_binding=stamp, _area=target)
        if action == "open_app":
            receipt["_source"] = data["source"]
    if confirmed and confirmed(player):
        return {**receipt, "already": True}
    if not hass.services.has_service(domain, service):
        raise Refusal("not_configured")
    check()
    house.verify()
    await hass.services.async_call(
        domain, service, data, blocking=True, context=context
    )
    if confirmed:
        for _ in range(9):
            current = hass.states.get(player_id)
            if (
                current
                and current.state not in OFFLINE
                and not current.attributes.get("restored")
                and confirmed(current)
            ):
                return receipt
            await asyncio.sleep(0.1)
    return {"status": "sent"}
