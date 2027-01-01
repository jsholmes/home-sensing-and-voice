"""One verified turn. The model can ask for an action, never approve one."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import logging
from contextlib import contextmanager
from datetime import timedelta
from functools import partial

from .home_actions import compile_step, outcome
from .home_assist import Assist
from .home_graph import snapshot
from .home_model import (
    Refusal,
    Review,
    binding,
    clean,
    idle_lights,
    in_room,
    inspect_house,
    plan,
    select,
    summarize_history,
)
from .television import position as seek_position
from .television import prepare_transport, resolve as resolve_tv, television, tv_binding
from . import (
    exit_path,
    cinema,
    light_memory,
    movie_levels,
    music_program,
    room_program,
    savant,
    tv_audio,
    viewing,
)

_LOGGER = logging.getLogger(__name__)
HISTORY = {
    "idle_lights",
    "motion",
    "occupancy",
    "light",
    "power",
    "temperature",
    "energy",
    "humidity",
    "fan",
    "shade",
    "opening",
    "network",
    "outlet",
    "speaker",
    "switch",
    "alert",
    "pool",
}


async def recent(hass, points, args, here, aliases):
    if (
        args.keys() - {"topic", "room", "name", "minutes"}
        or not isinstance(args.get("topic"), str)
        or args["topic"] not in HISTORY
    ):
        raise Refusal("unsupported_history")
    minutes = args.get("minutes", 60)
    if type(minutes) is not int or not 1 <= minutes <= 1440:
        raise Refusal("invalid_window")
    if args["topic"] == "idle_lights":
        if "name" in args or not isinstance(args.get("room", "all"), str):
            raise Refusal("invalid")
        points = in_room(points, args.get("room", "all"), here, aliases)
        selected = [p for p in points if p.kind == "occupancy"]
        if not selected:
            raise Refusal("no_coverage")
    else:
        selected = select(points, args, here, aliases)
    if len(selected) > 128 or (
        len(selected) > 20 and args["topic"] in {"power", "energy"} and minutes > 180
    ):
        raise Refusal("narrow_request")
    from homeassistant.components import recorder
    from homeassistant.components.recorder import history
    from homeassistant.util import dt as dt_util

    start = dt_util.utcnow() - timedelta(minutes=minutes)
    result = await recorder.get_instance(hass).async_add_executor_job(
        partial(
            history.get_significant_states,
            hass,
            start_time=start,
            entity_ids=[p.eid for p in selected],
            no_attributes=True,
            significant_changes_only=True,
        )
    )
    events = {
        k: [(s.last_changed or s.last_updated, clean(s.state, 48)) for s in v]
        for k, v in result.items()
    }
    if args["topic"] == "idle_lights":
        return idle_lights(points, events, start, minutes)
    return summarize_history(
        selected,
        events,
        minutes,
        lambda stamp: dt_util.as_local(stamp).isoformat(timespec="seconds"),
        start,
    )


def is_write(name, args):
    if name in ("tv_volume", "viewing_session", "movie_night"):
        return args.get("action") != "status"
    if name in (
        "combined_control",
        "tv_position",
        "room_lighting",
        "movie_volume",
        "exit_path",
    ):
        return True
    if name == "television":
        return args.get("action") not in ("status", "video_apps", "find_app")
    if name == "home_control":
        return args.get("preview") is not True
    if name == "music":
        return args.get("action") not in ("status", "stations")
    if name == "shopping":
        return args.get("action") != "list"
    if name == "timer":
        return args.get("action") != "status"
    return False


class House:
    """Shared only within this HA config entry. A review never survives reload."""

    def __init__(self, hass, policy, check):
        self.hass, self.policy, self.check = hass, policy, check
        self.here = policy["room"]
        self.aliases = policy.get("room_aliases", {})
        self.review = Review()
        self.paths = None
        self.movie_levels = None
        self.lighting = light_memory.Book()
        self.movie_links = {}
        self.movies = {}
        self.busy = set()
        self.active = True

    @contextmanager
    def reserve(self, entities, *, scene=False):
        """Reserve a plan atomically. Scenes can also affect unnamed entities."""
        keys = set(entities)
        if scene:
            keys.add("*")
        if "*" in self.busy or (scene and self.busy) or self.busy.intersection(keys):
            raise Refusal("busy")
        self.busy.update(keys)
        try:
            yield
        finally:
            self.busy.difference_update(keys)

    def for_origin(self, policy, check):
        # Share the physical write lock and pending approval, never the room.
        scoped = copy.copy(self)
        scoped.policy, scoped.here, scoped.check = policy, policy["room"], check
        return scoped

    def verify(self):
        if not self.active:
            raise Refusal("expired")
        self.check()

    def points(self, only=None):
        return snapshot(self.hass, self.policy, only)

    def prepare(self, requests):
        if isinstance(requests, light_memory.LightRequest):
            return requests.resolve(self)
        return plan(self.points(), requests, self.here, self.aliases)

    def compile(self, steps):
        tv_audio.protect_speaker(steps, self.policy)
        commands = [cmd for step in steps for cmd in compile_step(step)]
        for cmd in commands:
            if not self.hass.services.has_service(cmd.domain, cmd.service):
                raise Refusal("not_configured")
        return commands

    async def control(self, args, assist, check):
        if (
            args.keys() - {"steps", "preview", "_expect"}
            or type(args.get("preview", False)) is not bool
        ):
            raise Refusal("invalid")
        requests = args.get("steps")
        if self.policy.get("follow_device_area") is True and isinstance(requests, list):
            requests = [
                dict(s, room="here")
                if isinstance(s, dict)
                and s.get("kind") in ("light", "speaker")
                and "room" not in s
                else s
                for s in requests
            ]
        if isinstance(requests, list) and any(
            isinstance(step, dict) and "room" not in step for step in requests
        ):
            raise Refusal("need_room")
        steps = await savant.prepare(self, requests, check)
        if not savant.uses(steps):
            self.compile(steps)
        else:
            # Freeze the verified satellite room through an admin review.
            requests = [dict(requests[0], room=steps[0].targets[0].room)]
        review = any(s.review for s in steps)
        count = sum(len(s.targets) for s in steps)
        stamp = binding(steps, requests)
        if "_expect" in args and (not stamp or args["_expect"] != stamp):
            raise Refusal("changed")
        if args.get("preview"):
            return {
                "status": "preview",
                "would_need_approval": review,
                "targets": count,
                "plan": [s.describe()[:360] for s in steps],
            }
        check()
        if review:
            self.review.propose(steps, copy.deepcopy(requests))
            return {
                "status": "approval_required",
                "targets": count,
                "expires_seconds": 120,
                "where": "Home Assistant Settings, Devices and services, Jarvis Paired Input, Configure",
            }
        result = await self.execute(assist, steps, requests, check)
        if stamp and result.get("status") == "ok":
            result["_binding"] = stamp
        return result

    async def combined(self, args, assist, check, observed_tv):
        """One authenticated plan. No arbitrary lists of independent service calls."""
        if set(args) - {"_expect"} != {"home_control", "television"}:
            raise Refusal("invalid")
        req = args["home_control"]
        if not isinstance(req, dict) or set(req) != {"steps"}:
            raise Refusal("invalid")
        requests = req["steps"]
        if not isinstance(requests, list) or not 1 <= len(requests) <= 6:
            raise Refusal("invalid")
        for s in requests:
            if (
                not isinstance(s, dict)
                or set(s) - {"kind", "action", "room", "name", "value"}
                or "room" not in s
                or not (
                    s.get("kind") == "light"
                    and s.get("action") in ("on", "off", "set")
                    or s.get("kind") == "shade"
                    and s.get("action") in ("open", "close", "set")
                )
            ):
                raise Refusal("invalid")
        side = "home_control"
        try:
            steps = self.prepare(requests)
            if (
                any(s.review or s.fixed or s.partner for s in steps)
                or sum(len(s.targets) for s in steps) + 1 > 24
            ):
                raise Refusal("separate_request")
            if any(
                s.kind == "light" and self.policy.get("lights") is not True
                for s in steps
            ):
                raise Refusal("not_enabled")
            if any(not p.identity for s in steps for p in s.targets):
                raise Refusal("unavailable")
            self.compile(steps)
            side = "television"
            tv = prepare_transport(self, args["television"])
            if observed_tv.get(tv.room) and observed_tv[tv.room] != tv.app:
                raise Refusal("changed")
        except Refusal as exc:
            return {
                "status": "not_executed",
                "part": side,
                "reason": exc.data["status"],
            }
        # The model never supplies a fingerprint. The bridge may attach
        # one only when reusing a previously verified two-part receipt.
        stamp = binding(steps, requests)
        if "_expect" in args:
            tv_stamp = tv_binding(tv.room, tv.device, tv.player, tv.remote, tv.action)
            if (
                not stamp
                or args["_expect"]
                != hashlib.sha256((stamp + "." + tv_stamp).encode()).hexdigest()
            ):
                raise Refusal("changed")
        check()
        self.verify()
        result = await self.execute(assist, steps, requests, check, transport=tv)
        if stamp and result.get("status") == "ok":
            result["home_control"]["_binding"] = stamp
        return result

    async def decide(self, code, approve, context):
        self.verify()
        steps, requests = self.review.claim(code)
        if approve is not True:
            return {"status": "declined"}
        return await self.execute(
            Assist(self.hass, context, self.policy["device_id"]),
            steps,
            requests,
            self.verify,
        )

    async def execute(self, assist, steps, requests, check, *, transport=None):
        """Preflight all steps before one pass. No retries, including after a timeout."""
        keys = {p.eid for s in steps for p in s.targets}
        if transport:
            if keys.intersection(transport.keys) or savant.uses(steps):
                raise Refusal("overlap")
            keys.update(transport.keys)
        with self.reserve(
            keys,
            scene=any(s.kind == "scene" for s in steps),
        ):
            if savant.uses(steps):
                fresh = await savant.prepare(self, requests, check)
                if [s.fingerprint() for s in steps] != [s.fingerprint() for s in fresh]:
                    raise Refusal("changed")
                check()
                self.verify()
                return await savant.send(self, fresh[0], check)
            commands = self.compile(steps)
            if any(c.intent and all(p.exposed for p in c.targets) for c in commands):
                try:
                    await assist.get()
                except Exception as exc:
                    # This is discovery before any effect. The pinned route still uses HA.
                    _LOGGER.warning(
                        "Assist discovery unavailable (%s)", type(exc).__name__
                    )
            current = self.prepare(requests)
            if [s.fingerprint() for s in steps] != [s.fingerprint() for s in current]:
                raise Refusal("changed")
            commands = self.compile(current)
            if transport is None:
                return await self._dispatch(assist, steps, commands, check)
            # Discovery may have awaited I/O. Revalidate both sides under the
            # same reservation before starting either task.
            fresh = prepare_transport(
                self, {"room": transport.room, "action": transport.action}
            )
            if fresh != transport:
                raise Refusal("changed")
            check()
            self.verify()

            async def bounded(operation, *args):
                try:
                    async with asyncio.timeout(4.4):
                        return await operation(*args)
                except Refusal as exc:
                    return exc.data
                except Exception:
                    return {"status": "unconfirmed"}

            async with asyncio.TaskGroup() as group:
                home = group.create_task(
                    bounded(self._dispatch, assist, steps, commands, check)
                )
                tv = group.create_task(
                    bounded(transport.run, self, assist.context.context, check)
                )
            ok = (
                home.result().get("status") == "ok"
                and tv.result().get("status") == "ok"
            )
            return {
                "status": "ok" if ok else "partial",
                "home_control": home.result(),
                "television": tv.result(),
            }

    async def _dispatch(self, assist, steps, commands, check):
        sent = set()
        routes = set()
        failed = False
        for cmd in commands:
            try:
                check()
                self.verify()
                # Never retarget after the approval or silently fall back after dispatch.
                fresh = {p.eid: p for p in self.points({p.eid for p in cmd.targets})}
                if any(fresh.get(p.eid) != p for p in cmd.targets):
                    raise Refusal("changed")
                slots = assist.resolve(cmd) if cmd.intent and assist.api else None
                if slots is not None:
                    routes.add("assist")
                    await assist.invoke(cmd.intent, slots)
                else:
                    routes.add("pinned")
                    await self.hass.services.async_call(
                        cmd.domain,
                        cmd.service,
                        {"entity_id": [p.eid for p in cmd.targets], **cmd.data},
                        blocking=True,
                        context=assist.context.context,
                    )
                sent.update(p.eid for p in cmd.targets)
            except Exception as exc:
                failed = True
                _LOGGER.warning("House action unconfirmed (%s)", type(exc).__name__)
                break
        _LOGGER.info(
            "House action routes=%s requested=%d sent=%d",
            ",".join(sorted(routes)),
            len(commands),
            len(sent),
        )
        for n in range(8):
            latest = {p.eid: p for p in self.points(sent)} if sent else {}
            result = outcome(steps, latest, sent, failed)
            if (
                result["confirmed"] == result["targets"]
                or failed
                or all(
                    s.kind == "scene" or s.action in ("stop", "fade_out") for s in steps
                )
                or n == 7
            ):
                return result
            await asyncio.sleep(0.1)
        raise Refusal("unconfirmed")


class HouseholdTurn:
    def __init__(self, house, legacy, context, check):
        self.house, self.legacy, self.check = house, legacy, check
        self.assist = Assist(house.hass, context, house.policy["device_id"])
        self.used = False
        self.video_started = False
        self.origin = None
        self.observed_tv = {}
        self.room_plan = None

    @property
    def suppress_listening(self):
        return self.video_started or self.legacy.suppress_listening

    async def call(self, name, args):
        prepared, self.room_plan = self.room_plan, None
        if name == "room_prepare" and self.origin:
            self.house.lighting.receipts.pop(self.origin, None)
        if name in ("room_prepare", "room_run"):
            try:
                if name == "room_prepare":
                    if self.used:
                        raise Refusal("blocked")
                    self.used = True
                    if not isinstance(args, dict):
                        raise Refusal("invalid")
                    return room_program.observe(self, args)
                if not self.used or prepared is None or not isinstance(args, dict):
                    raise Refusal("blocked")
                return await room_program.run(self, prepared, args)
            except Refusal as exc:
                return {**exc.data, "dispatched": False}
            except Exception:
                return {
                    "status": "unconfirmed" if name == "room_run" else "unavailable"
                }
        if not isinstance(args, dict):
            return {"status": "invalid"}
        write = is_write(name, args)
        if write:
            if self.used:
                return {"status": "blocked"}
            self.used = True
        house = self.house
        try:
            self.check()
            house.verify()
            if house.policy.get("follow_device_area") is True:
                if name == "television" and "room" not in args:
                    args = dict(args, room="here")
                if (
                    name == "home_status"
                    and args.get("topic") in ("light", "speaker")
                    and "room" not in args
                ):
                    args = dict(args, room="here")
            if (
                write
                and self.origin
                and not (
                    name == "room_lighting"
                    and args.get("action")
                    in ("undo", "list", "preview", "preview_except")
                )
            ):
                house.lighting.receipts.pop(self.origin, None)
            if name in ("light_status", "music"):
                if name == "music" and isinstance(args.get("room"), str):
                    from .home_graph import canonical

                    args = {**args, "room": canonical(args["room"], house.aliases)}
                if name == "music" and music_program.OPTIONS.intersection(args):
                    return await music_program.handle(self, args)
                return await self.legacy.call(name, args)
            if name == "exit_path":
                return await exit_path.handle(self, args)
            if name == "movie_volume":
                return await movie_levels.handle(self, args)
            if name == "room_lighting":
                return await light_memory.handle(self, args)
            if name == "tv_position":
                if args.get("action") == "move_movie":
                    from . import movie_handoff

                    return await movie_handoff.execute(self, args)
                result = await seek_position(self, args)
                if result.get("advanced") is True:
                    self.video_started = True
                return result
            if name == "movie_night":
                result = await cinema.session(self, args)
                if (
                    "_film" in args
                    and args.get("action") == "start"
                    and result.get("status") in ("sent", "ok")
                ):
                    self.video_started = True
                if (
                    "resumed" in result.get("confirmed", ())
                    and args.get("action") == "resume"
                ):
                    self.video_started = True
                return result
            if name == "viewing_session":
                return await viewing.session(self, args)
            if name == "tv_volume":
                if "source" in args:
                    return await tv_audio.receiver(self, args)
                return await tv_audio.volume(self, args)
            if name == "combined_control":
                if (
                    not house.here
                    or not self.origin
                    or self.origin
                    != (
                        house.policy.get("device_id"),
                        house.policy.get("satellite_id"),
                        house.here,
                    )
                    or house.policy.get("follow_device_area") is not True
                    or house.policy.get("playback") is not True
                ):
                    return {"status": "blocked"}
                result = await house.combined(
                    args, self.assist, self.check, self.observed_tv
                )
                tv = result.get("television", {})
                if (
                    tv.get("status") == "ok"
                    and args["television"]["action"] == "resume"
                    and tv.get("_area") == house.here
                ):
                    self.video_started = True
                return result
            if name == "television":
                if (
                    args.get("action") == "wake"
                    and viewing.version(house.policy, self.origin) == 3
                    and resolve_tv(house, args)[0] == house.here
                ):
                    # A raw wake cannot substitute for an authorized local start.
                    return {"status": "blocked"}
                result = await television(
                    house, args, self.assist.context.context, self.check
                )
                if args.get("action") == "status" and result.get("status") == "ok":
                    self.observed_tv[result["room"]] = result.get("app")
                if args.get("action") == "launch_title" and result.get("status") in (
                    "ok",
                    "sent",
                ):
                    self.video_started = True
                return result
            if name == "home_status":
                extras = await savant.extra(house, args.get("topic"), self.check)
                return inspect_house(
                    [*house.points(), *extras], args, house.here, house.aliases
                )
            if name == "home_history":
                return await recent(
                    house.hass, house.points(), args, house.here, house.aliases
                )
            if name == "home_control":
                before = (
                    house.lighting.before_lights(self, args) if self.origin else None
                )
                result = await house.control(args, self.assist, self.check)
                house.lighting.after_lights(self, before, result)
                return result
            if name == "timer":
                return await self.assist.timer(args, self.check)
            if name == "shopping":
                return await self.assist.shopping(args, house.points(), self.check)
            return {"status": "unsupported"}
        except Refusal as exc:
            return exc.data
        except Exception as exc:
            _LOGGER.warning("Household request unavailable (%s)", type(exc).__name__)
            return {"status": "unconfirmed" if write else "unavailable"}
