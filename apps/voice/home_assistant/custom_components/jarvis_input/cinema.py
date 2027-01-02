"""A bounded projection-room transaction. No stored macros, service names or retries."""

from __future__ import annotations

import asyncio
import copy
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
import logging
import time

from . import movie_levels, savant, television, tv_audio, video, viewing
from .home_model import Refusal, string

_LOGGER = logging.getLogger(__name__)
WARMUP = 82
POLL = 1.8
APP_WAIT = 2.0
MAX_AGE = 6 * 3600
START = {"action": "start", "source": "apple_tv"}


def require(ok, reason="changed"):
    if not ok:
        raise Refusal(reason)


def options(args):
    action = args.get("action")
    if action == "start":
        require(
            not set(args) - {"action", "app", "dim", "volume", "_film", "_watch"},
            "invalid",
        )
        require(
            type(args.get("dim", 15)) is int and 1 <= args.get("dim", 15) <= 100,
            "invalid",
        )
        if "volume" in args:
            require(
                type(args["volume"]) is int and 1 <= args["volume"] <= 65, "invalid"
            )
        if "_watch" in args:
            require(
                args["_watch"] is True
                and set(args) == {"action", "app", "_film", "_watch"},
                "invalid",
            )
        if "_film" in args:
            film = args["_film"]
            require(
                isinstance(film, dict)
                and set(film) == {"title", "year", "path"}
                and string(film["title"])
                and video.canonical(film["title"])
                and type(film["year"]) is int
                and 1880 <= film["year"] <= 2100,
                "invalid",
            )
            video.destination(args.get("app"), film["path"])
        if "app" in args:
            app = args["app"]
            require(
                isinstance(app, str)
                and 0 < len(app) <= 48
                and app == app.strip()
                and all(c.isalnum() or c in " .+'-" for c in app)
                and television.app_key(app) not in ("", "appstore"),
                "invalid",
            )
    else:
        require(
            set(args) == {"action"}
            and action in ("status", "cancel", "break", "restore", "resume"),
            "invalid",
        )
    return action


def lamps(house, dim):
    (step,) = house.prepare([dict(kind="light", room="here", action="set", value=dim)])
    require(not step.review and len(step.targets) <= 24, "need_review")
    for p in step.targets:
        require(
            p.room == house.here and p.identity and p.state in ("on", "off"),
            "unavailable",
        )
        if p.state == "on":
            require(
                type(p.attrs.get("level")) is int and 1 <= p.attrs["level"] <= 100,
                "unavailable",
            )
    return step


def stamp(house, p):
    state = house.hass.states.get(p.eid)
    return (p, getattr(state, "last_updated", None))


def capture(house, step):
    return {p.eid: stamp(house, p) for p in step.targets}


@dataclass
class Record:
    origin: tuple
    held: tuple
    app: str | None
    dim: int
    film: dict | None = None
    requested: int | None = None
    level: int | None = None
    at: float = field(default_factory=time.monotonic)
    phase: str = "starting"
    stage: str = "route"
    reason: str | None = None
    limits: dict = field(default_factory=dict)
    lights: dict = field(default_factory=dict)
    pending: dict = field(default_factory=dict)
    preserved: int = 0
    paused: tuple | None = None
    task: asyncio.Task | None = None
    done: list = field(default_factory=list)
    stop: bool = False
    watch: bool = False

    @property
    def volume(self):
        return self.held[2].movie if self.level is None else self.level

    @property
    def audio_request(self):
        return dict(action="set", room="here", value=self.volume)

    def result(self):
        data = dict(
            phase=self.phase,
            stage=self.stage,
            confirmed=list(self.done),
            lighting=len(self.lights),
            preserved=self.preserved,
        )
        if self.limits:
            data["saved_lighting"] = True
        if self.phase == "starting":
            return dict(data, status="sent")
        if self.reason:
            return dict(data, status=self.reason)
        if self.phase == "ready":
            if self.app:
                data["app"] = self.app
            if self.watch:
                return dict(data, status="ok")
            data["volume"] = self.volume
            if not self.limits:
                data["dim"] = self.dim
        return dict(data, status="ok")

    def end(self, reason):
        self.phase = "stopped"
        self.reason = reason
        _LOGGER.info("Movie setup stopped at %s (%s)", self.stage, reason)
        return self.result()


def active(reply):
    obs = viewing.signals(reply)
    status = reply["status"]
    if status == "ready":
        require("observed_source" not in reply)
        source = reply.get("source")
    elif status == "busy" and "observed_source" in reply:
        require("source" not in reply)
        source = reply["observed_source"]
    elif status == "off" and all(obs.values()):
        return "off"
    elif status == "busy" and not reply.get("source"):
        return "busy"
    else:
        raise Refusal("other_input" if status == "other_input" else "unavailable")
    require(source == "apple_tv", "other_input")
    require(not any(obs.values()))
    return source


class Operation:
    def __init__(self, turn, rec):
        self.turn = turn
        self.house = turn.house
        self.rec = rec
        self.keys, self.profile, self.route, version = rec.held
        self.player, self.remote = self.keys[:2]
        self.tv = (self.route, (self.player, self.remote))
        require(version == 3, "blocked")

    def check(self):
        self.turn.check()
        self.house.verify()
        require(not self.rec.stop, "cancelled")
        require(
            self.rec.origin == self.turn.origin
            and viewing.resources(self.turn) == self.rec.held
        )
        require(self.house.movies.get(self.house.here) is self.rec)
        require(time.monotonic() - self.rec.at < MAX_AGE, "expired")

    async def source(self):
        self.check()
        reply = await savant.exchange(self.house, "view-status", self.check)
        self.check()
        return active(reply)

    def state(self):
        return viewing.playback_state(self.house, self.player)

    def selected(self):
        film = self.rec.film
        return bool(
            film
            and video.exact(
                self.house.hass.states.get(self.player),
                self.rec.app,
                film["title"],
                film["year"],
                film["path"],
            )
        )

    def preflight_title(self):
        if not self.rec.film:
            return
        self.check()
        require(self.house.policy.get("video_enabled") is True, "not_configured")
        state = self.house.hass.states.get(self.player)
        require(video.fresh(state), "unavailable")
        require(
            state.state in ("idle", "off")
            or state.state in ("playing", "paused")
            and self.selected(),
            "other_content",
        )
        video.installed(state, self.rec.app)
        require(
            self.house.hass.services.has_service("media_player", "play_media"),
            "not_configured",
        )

    async def play_title(self, baseline, old):
        r = self.rec
        r.stage = "title"
        self.preflight_title()
        self.check_lamps(baseline)
        # A title link can autoplay. Do not let it start at an unexpectedly
        # high receiver level even if a lower final preset was requested.
        require(old.level <= r.volume, "check_volume")

        async def check_resume():
            self.check_lamps(baseline)
            now = await self.verify_route(preset=True)
            require(now.level == old.level, "changed")
            self.check_lamps(baseline)

        result = await video.launch(
            self.house,
            self.player,
            dict(r.film, app=r.app),
            self.turn.assist.context.context,
            self.check,
            authorize_resume=check_resume,
        )
        self.check()
        require(
            result.get("playing") is True
            and self.selected()
            and self.state() == "playing",
            "unconfirmed",
        )
        r.done.extend(("app", "title"))

    def app(self):
        if not self.rec.app:
            return None
        requested = self.rec.app
        if self.rec.film:
            requested = video.installed(
                self.house.hass.states.get(self.player), requested
            )
        app = television.prepare_app(
            self.house, dict(room="here", action="open_app", app=requested)
        )
        require(app.keys == (self.player, self.remote) and app.room == self.house.here)
        require(
            app.state not in ("playing", "buffering") or app.app == app.installed,
            "other_input",
        )
        return app

    async def audio(self, *, preset=True):
        self.check()
        if not preset:
            tv_audio.verify_identity(
                self.route, await tv_audio.http(self.route, tv_audio.DEVICE)
            )
            result = await tv_audio.read(self.route)
        else:
            result = await tv_audio.volume(
                self.turn, self.rec.audio_request, held=self.tv, probe=True
            )
            require(isinstance(result, tv_audio.State), "unavailable")
        self.check()
        return result

    async def verify_route(self, *, preset=False):
        require(await self.source() == "apple_tv", "changed")
        return await self.audio(preset=preset)

    def compile(self, steps):
        return [replace(c, intent=None, slots=None) for c in self.house.compile(steps)]

    def check_lamps(self, baseline):
        if baseline is None and self.rec.watch:
            self.check()
            return None
        step = lamps(self.house, self.rec.dim)
        require(capture(self.house, step) == baseline)
        return step

    def reconcile(self, *, immediate=False):
        """Recover levels on readback even if dispatch lost its response.

        A later observation needs the same HA service context or its child.
        Do not take ownership of someone else's matching manual adjustment.
        """
        r = self.rec
        if not r.pending:
            return 0
        current = {p.eid: p for p in lamps(self.house, r.dim).targets}
        hit = 0
        for eid, (prior, before, expected, request_id) in tuple(r.pending.items()):
            now = current.get(eid)
            if not now or now.identity != prior.identity:
                del r.pending[eid]
                continue
            if now == prior:
                continue
            state = self.house.hass.states.get(eid)
            ctx = getattr(state, "context", None)
            same = request_id and request_id in (
                getattr(ctx, "id", None),
                getattr(ctx, "parent_id", None),
            )
            if (
                now.state == "on"
                and abs(now.attrs["level"] - expected) <= 1
                and (same or immediate)
            ):
                r.lights[eid] = (before, stamp(self.house, now))
                hit += 1
            del r.pending[eid]
        return hit

    async def illuminate(self, step, changes):
        if not changes:
            return
        steps = [
            replace(
                step,
                targets=tuple(p for p in step.targets if changes.get(p.eid) == value),
                value=value,
            )
            for value in sorted(set(changes.values()))
        ]
        self.check()
        commands = self.compile(steps)
        request_id = getattr(self.turn.assist.context.context, "id", None)
        self.rec.pending = {
            p.eid: (
                p,
                self.rec.lights.get(p.eid, (p.attrs["level"],))[0],
                changes[p.eid],
                request_id,
            )
            for p in step.targets
            if p.eid in changes
        }
        try:
            receipt = await self.house._dispatch(
                self.turn.assist, steps, commands, self.check
            )
        except BaseException:
            # Including cancellation. Never issue a second service call or
            # let a failed readback hide the original timeout.
            try:
                self.reconcile(immediate=True)
            except Exception:
                _LOGGER.info("Movie light observation still pending")
            raise
        hit = self.reconcile(immediate=True)
        self.check()
        require(hit == len(changes) == receipt.get("confirmed"), "unconfirmed")

    async def finish(self, baseline):
        r = self.rec
        self.check()
        self.check_lamps(baseline)
        r.stage = "app"
        plan = self.app()
        r.stage = "receiver"
        old = await self.verify_route(preset=True)
        r.done.append("route")
        self.check_lamps(baseline)
        if r.film:
            await self.play_title(baseline, old)
        elif plan:
            r.stage = "app"
            result = await plan.run(
                self.house, self.turn.assist.context.context, self.check
            )
            if result.get("status") == "sent" and not result.get("verified_app"):
                # A cold app can take longer than the normal transport turn.
                # Observe only. Never launch the app a second time.
                until = time.monotonic() + APP_WAIT
                while time.monotonic() < until:
                    await asyncio.sleep(0.15)
                    self.check()
                    pending = self.app()
                    require(
                        (pending.device, pending.keys, pending.installed)
                        == (plan.device, plan.keys, plan.installed)
                    )
                    if pending.app == plan.installed:
                        result = {"verified_app": True}
                        break
                    require(pending.app in (None, plan.app))
            require(result.get("verified_app") is True, "unconfirmed")
            r.done.append("app")
        if r.watch:
            r.phase = "ready"
            r.stage = "complete"
            return r.result()
        r.stage = "volume"
        self.check_lamps(baseline)
        require(await self.source() == "apple_tv")
        if plan:
            require(self.app().app == plan.installed)
            if r.film:
                require(self.selected() and self.state() == "playing", "changed")
        result = await tv_audio.volume(
            self.turn, self.rec.audio_request, held=self.tv, baseline=old
        )
        require(
            result.get("confirmed") is True and result.get("level") == self.rec.volume,
            "unconfirmed",
        )
        r.done.append("volume")
        r.stage = "lights"
        require((await self.verify_route(preset=True)).level == self.rec.volume)
        if plan:
            require(self.app().app == plan.installed)
            if r.film:
                require(self.selected() and self.state() == "playing", "changed")
        step = self.check_lamps(baseline)
        changes = {
            p.eid: r.limits.get(p.eid, r.dim)
            for p in step.targets
            if p.state == "on" and p.attrs["level"] > r.limits.get(p.eid, r.dim)
        }
        await self.illuminate(step, changes)
        r.done.append("lights")
        r.phase = "ready"
        r.stage = "complete"
        _LOGGER.info("Movie setup verified (%d dimmers)", len(r.lights))
        return r.result()

    async def warm(self, locks, baseline, woke):
        r = self.rec
        try:
            with locks:
                first = time.monotonic()
                observed = False
                async with asyncio.timeout(WARMUP):
                    while True:
                        await asyncio.sleep(POLL)
                        self.check_lamps(baseline)
                        source = await self.source()
                        if source == "busy" and not observed:
                            continue
                        if (
                            source == "off"
                            and not observed
                            and "start_requested" in r.done
                            and time.monotonic() - first < 6
                        ):
                            continue
                        require(source == "apple_tv")
                        observed = True
                        if self.state() == "off" and not woke:
                            # One discrete player wake after the controller and
                            # its independently pinned receiver agree on input.
                            await self.audio(preset=False)
                            self.check_lamps(baseline)
                            if self.state() == "off":
                                control = self.house.hass.states.get(self.remote)
                                require(
                                    control
                                    and control.state == "on"
                                    and not control.attributes.get("restored")
                                    and self.house.hass.services.has_service(
                                        "remote", "send_command"
                                    ),
                                    "unavailable",
                                )
                                self.check()
                                r.stage = "player"
                                woke = True
                                await self.house.hass.services.async_call(
                                    "remote",
                                    "send_command",
                                    {"entity_id": self.remote, "command": ["wakeup"]},
                                    blocking=True,
                                    context=self.turn.assist.context.context,
                                )
                            continue
                        if self.state() == "off":
                            continue
                        require(self.state() != "unavailable", "unavailable")
                        if r.app and not self.house.hass.states.get(
                            self.player
                        ).attributes.get("source_list"):
                            continue
                        await self.finish(baseline)
                        return
        except Refusal as exc:
            r.end(exc.data["status"])
        except TimeoutError:
            r.end("unconfirmed")
        except asyncio.CancelledError:
            r.end("cancelled")
            raise
        except Exception:
            r.end("unconfirmed")
        finally:
            r.task = None

    async def start(self, locks, step):
        r = self.rec
        baseline = capture(self.house, step) if step else None
        if step:
            self.compile([step])
        player = self.house.hass.states.get(self.player)
        remote = self.house.hass.states.get(self.remote)
        require(
            self.state() != "unavailable"
            and remote
            and remote.state == "on"
            and not remote.attributes.get("restored"),
            "unavailable",
        )
        if r.film:
            r.stage = "title"
            self.preflight_title()
        elif r.app:
            r.stage = "app"
            catalog = player.attributes.get("source_list")
            if catalog or self.state() != "off":
                television.resolve_app(r.app, catalog)
            if self.state() != "off":
                self.app()
            require(
                self.house.hass.services.has_service("media_player", "select_source"),
                "not_configured",
            )
        r.stage = "route"
        initial = await self.source()
        require(initial != "busy", "busy")
        self.check_lamps(baseline)
        if initial == "off":
            result = await viewing.session(
                self.turn, START, held=r.held, expected="off"
            )
            require(
                result.get("status") in ("ok", "sent")
                and result.get("source") == "apple_tv",
                result.get("status", "unconfirmed"),
            )
            r.done.append("start_requested")
        elif self.state() != "off" and not r.film:
            return await self.finish(baseline)
        # An accepted request may outlive the response, never the configuration,
        # paired origin, exact route, or monotonic deadline. No durable queue.
        self.check()
        self.turn = copy.copy(self.turn)
        self.turn.check = self.house.check
        held = locks.pop_all()
        try:
            r.task = asyncio.create_task(self.warm(held, baseline, False))
        except BaseException:
            held.close()
            raise
        return r.result()

    def transport(self, action):
        cmd = television.prepare_transport(self.house, dict(action=action, room="here"))
        require(cmd.keys == (self.player, self.remote))
        require(cmd.content and cmd.app, "unknown_content")
        if self.rec.app:
            current = self.app()
            require(current.app == current.installed)
        if self.rec.film:
            require(self.selected(), "other_content")
        return cmd

    def pause_stamp(self, cmd):
        return (
            cmd.app,
            cmd.content,
            getattr(self.house.hass.states.get(self.player), "last_changed", None),
        )

    async def change(self, action, step):
        r = self.rec
        resume = action == "resume"
        r.stage = action
        r.done = []
        if action != "restore":
            await self.verify_route()
            cmd = self.transport("resume" if resume else "pause")
            if resume:
                require(cmd.state == "paused" and r.paused == self.pause_stamp(cmd))
            else:
                require(cmd.state in ("playing", "paused"))
                result = await cmd.run(
                    self.house, self.turn.assist.context.context, self.check
                )
                require(result.get("status") == "ok", "unconfirmed")
                r.done.append("paused")
                paused = self.transport("resume")
                require(
                    paused.state == "paused"
                    and (paused.app, paused.content) == (cmd.app, cmd.content)
                )
                r.paused = self.pause_stamp(paused)
        self.check()
        current = capture(self.house, lamps(self.house, r.dim))
        original = capture(self.house, step)
        changes = {}
        for eid, (before, expected) in tuple(r.lights.items()):
            if expected != current.get(eid) or expected != original.get(eid):
                # A person touched a lamp. Relinquish it even if the level later matches.
                r.preserved += 1
                del r.lights[eid]
                continue
            goal = r.limits.get(eid, r.dim) if resume else before
            if expected[0].attrs["level"] != goal:
                changes[eid] = goal
        await self.illuminate(step, changes)
        r.done.append("lights")
        if resume:
            await self.verify_route()
            require(self.pause_stamp(self.transport("resume")) == r.paused)
            result = await cmd.run(
                self.house, self.turn.assist.context.context, self.check
            )
            require(result.get("status") == "ok", "unconfirmed")
            r.done.append("resumed")
            r.paused = None
        r.phase = {"break": "break", "resume": "ready", "restore": "restored"}[action]
        r.stage = "complete"
        r.reason = None
        result = r.result()
        if resume:
            result.pop("volume", None)
        return result

    async def report(self):
        r = self.rec
        result = r.result()
        if r.phase in ("ready", "break"):
            now = await self.verify_route()
            result["volume"] = now.level
            result["muted"] = now.muted
            if r.app:
                plan = self.app()
                require(plan.app == plan.installed)
                result["app"] = plan.installed
            current = capture(self.house, lamps(self.house, r.dim)) if r.lights else {}
            result["manual_changes"] = sum(
                expected != current.get(eid) for eid, (_, expected) in r.lights.items()
            )
            if r.film:
                result["title_matches"] = self.selected()
                if result["title_matches"]:
                    state = self.house.hass.states.get(self.player)
                    result["year_verified"] = (
                        state.attributes.get("media_year") is not None
                    )
                if not result["title_matches"] or self.state() != (
                    "playing" if r.phase == "ready" else "paused"
                ):
                    result["adjusted"] = True
            result["playback"] = self.state()
            if (
                result["manual_changes"]
                or now.muted
                or (not r.watch and now.level != self.rec.volume)
            ):
                result["adjusted"] = True
        return result


async def session(turn, args):
    action = options(args)
    house = turn.house
    held = viewing.resources(turn)
    require(
        held[3] == 3
        and house.policy.get("lights") is True
        and house.policy.get("playback") is True
        and house.policy.get("follow_device_area") is True
        and turn.origin
        == (
            house.policy.get("device_id"),
            house.policy.get("satellite_id"),
            house.here,
        ),
        "blocked",
    )
    if "volume" in args:
        movie_levels.verify_level(args["volume"], held[2])
    r = house.movies.get(house.here)
    if r:
        require(r.origin == turn.origin and r.held == held)
        if time.monotonic() - r.at >= MAX_AGE:
            house.movies.pop(house.here)
            r = None
    if r and r.pending and not r.task and r.phase == "stopped":
        Operation(turn, r).reconcile()
    if action == "cancel":
        require(r and r.task and r.phase == "starting", "not_running")
        r.stop = True
        return {"status": "ok", "phase": "cancelling", "confirmed": list(r.done)}
    if action == "status":
        require(r, "no_session")
        return await Operation(turn, r).report()
    if r and r.task:
        if (
            not r.stop
            and action == "start"
            and r.watch == args.get("_watch", False)
            and r.film == args.get("_film")
            and (r.app, r.dim, r.requested)
            == (
                args.get("app"),
                args.get("dim", 15),
                args.get("volume"),
            )
        ):
            return r.result()
        raise Refusal("busy")
    if action == "start":
        app, dim = args.get("app"), args.get("dim", 15)
        if r and r.phase in ("ready", "break"):
            source = await Operation(turn, r).source()
            if source != "off" and not (
                r.watch
                and not r.lights
                and Operation(turn, r).state() in ("off", "idle")
            ):
                require(
                    r.watch == args.get("_watch", False)
                    and r.film == args.get("_film")
                    and (r.app, r.dim, r.requested) == (app, dim, args.get("volume"))
                    and r.phase == "ready",
                    "active_session",
                )
                return await Operation(turn, r).report()
        if r and r.phase == "stopped" and r.lights:
            raise Refusal("restore_first")
        previous = r
        r = Record(
            turn.origin,
            held,
            app,
            dim,
            requested=args.get("volume"),
            watch=args.get("_watch", False),
            film=copy.deepcopy(args.get("_film")),
        )
        if previous and previous.phase == "ready" and previous.lights:
            # A separate shutdown may have left these lamps dimmed. Preserve
            # the original levels only if the exact fixtures are untouched.
            current = capture(house, lamps(house, dim))
            r.lights = {
                k: entry
                for k, entry in previous.lights.items()
                if current.get(k) == entry[1]
            }
    else:
        require(r, "no_session")
        require(
            (action == "break" and r.phase == "ready")
            or (action == "resume" and r.phase == "break")
            or (
                action == "restore"
                and (
                    r.phase in ("ready", "break") or (r.phase == "stopped" and r.lights)
                )
            ),
            "not_running",
        )
    op = Operation(turn, r)
    step = None if action == "start" and r.watch else lamps(house, r.dim)
    with ExitStack() as locks:
        locks.enter_context(
            house.reserve(
                (*held[0], *(p.eid for p in step.targets)) if step else held[0]
            )
        )
        if action == "start":
            r.level = await movie_levels.target(turn, held, args)
            turn.check()
            house.verify()
            require(
                viewing.resources(turn) == held
                and (r.watch or lamps(house, dim) == step)
            )
        if action == "start" and not r.watch and "dim" not in args:
            from .light_memory import movie_limits

            r.limits = await movie_limits(turn, step)
            turn.check()
            house.verify()
            require(lamps(house, dim) == step)
        house.movies[house.here] = r
        if action == "restore":
            r.stop = False
        try:
            op.check()
            async with asyncio.timeout(8.4):
                if action == "start":
                    return await op.start(locks, step)
                return await op.change(action, step)
        except asyncio.CancelledError:
            r.end("unconfirmed")
            raise
        except Refusal as exc:
            return r.end(exc.data["status"])
        except Exception:
            return r.end("unconfirmed")
