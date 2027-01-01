"""Move a verified film between two active displays. No room power or web lookup."""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import time

from . import cinema, savant, television as tv, tv_audio, video, viewing
from .home_model import Refusal, string

AGE = 6 * 3600
POLL = 0.1
WAIT = 2.4


def require(ok, reason="changed"):
    if not ok:
        raise Refusal(reason)


def enabled(policy, origin):
    """Authorize only the commissioned projection player and fixed player together."""
    projection = policy.get("viewing")
    fixed = policy.get("panel")
    return (
        policy.get("video_enabled") is True
        and isinstance(projection, viewing.Profile)
        and isinstance(fixed, viewing.Panel)
        and len(policy.get("apple_tvs", {})) == 2
        and viewing.version(
            policy, (projection.speaker, projection.satellite, projection.room)
        )
        in (1, 3)
        and viewing.version(policy, (fixed.speaker, fixed.satellite, fixed.room)) == 2
        and viewing.version(policy, origin) in (1, 2, 3)
    )


def identity(state):
    """Compare locally, never interpret content identifiers as destinations."""
    attrs = state.attributes
    item = attrs.get("media_content_id")
    require(
        isinstance(item, str)
        and item.strip()
        and len(item) <= 512
        and string(attrs.get("media_title"))
        and attrs.get("media_content_type") in ("video", "movie", None)
        and all(
            attrs.get(k) is None
            for k in ("media_series_title", "media_episode", "media_season")
        ),
        "unknown_movie",
    )
    return tv.program_id(state) + (attrs.get("media_year"),)


@dataclass(frozen=True)
class Proven:
    at: float
    device: str
    program: tuple
    app: str
    path: str
    title: str
    year: int

    def uri(self):
        return video.destination(self.app, self.path)


def remember(house, player_id, args):
    """Keep a verified, typed link in RAM only. Discard incomplete evidence."""
    try:
        state = house.hass.states.get(player_id)
        if (
            not state
            or state.state != "playing"
            or house.policy.get("video_enabled") is not True
        ):
            return
        app, title, year = args["app"], args["title"], args["year"]
        if not video.exact(state, app, title, year):
            return
        target = next(
            (
                device
                for room, device in house.policy["apple_tvs"].items()
                if tv.resolve(house, dict(room=room, action="status"))[1] == player_id
            ),
            None,
        )
        if not target:
            return
        proof = Proven(
            time.monotonic(), target, identity(state), app, args["path"], title, year
        )
        proof.uri()
        house.movie_links[player_id] = proof
    except (ValueError, KeyError, TypeError, Refusal, AttributeError):
        return


@dataclass(frozen=True)
class Side:
    room: str
    device: str
    player: str
    remote: str


def sides(turn):
    house = turn.house
    policy = house.policy
    require(enabled(policy, turn.origin), "not_configured")
    require(
        turn.origin
        == (policy.get("device_id"), policy.get("satellite_id"), house.here),
        "wrong_room",
    )
    profiles = (policy["viewing"], policy["panel"])
    pair = []
    for profile in profiles:
        room, player, remote = tv.resolve(
            house, dict(room=profile.room, action="status")
        )
        require(room == profile.room)
        pair.append(Side(room, profile.device, player, remote))
    require(len({x for i in pair for x in (i.remote, i.player)}) == 4)
    if pair[1].room == house.here:
        pair.reverse()
    require(pair[0].room == house.here)
    return (*pair, policy["tv_audio"], profiles)


class Transfer:
    def __init__(self, turn):
        self.turn = turn
        self.house = turn.house
        self.hass = turn.house.hass
        self.bound = sides(turn)
        self.source, self.target, self.route, self.profiles = self.bound
        self.dispatched = False
        self.started = None
        self.moving = False
        self.done = False
        self.paused = False
        self.stage = "source"
        self.place = None

    def check(self):
        self.turn.check()
        self.house.verify()
        require(sides(self.turn) == self.bound)
        for end in (self.source, self.target):
            peer = self.hass.states.get(end.remote)
            require(video.fresh(peer) and peer.state == "on", "remote_unavailable")

    def state(self, end):
        self.check()
        s = self.hass.states.get(end.player)
        require(video.fresh(s), "player_unavailable")
        return s

    def services(self, *names):
        require(
            all(self.hass.services.has_service("media_player", n) for n in names),
            "not_configured",
        )

    def primary(self, *, after=False):
        s = self.state(self.source)
        require(s.state in ("playing", "paused"), "no_playback")
        key = identity(s)
        point, total, _ = tv.observed_position(s, datetime.now(timezone.utc))
        if self.started is None:
            self.key = key
            self.started = time.monotonic()
            self.original = point
            self.moving = s.state == "playing"
            self.paused = not self.moving
        expected = self.original + (
            time.monotonic() - self.started if self.moving else 0
        )
        require(
            key == self.key
            and (s.state == "playing") == (self.moving and not after)
            and abs(point - expected) <= 3,
            "source_changed",
        )
        require(total >= 60 and 0 <= point < total - 10, "position_unavailable")
        self.place = point
        return point

    def destination(self, mode=None):
        s = self.state(self.target)
        require(
            s.state in ("playing", "paused") and (not mode or s.state == mode),
            "destination_changed",
        )
        require(identity(s) == self.key, "different_movie")
        flags = s.attributes.get("supported_features")
        require(
            isinstance(flags, int)
            and not isinstance(flags, bool)
            and flags >= 0
            and flags & tv.SEEK,
            "seek_unavailable",
        )
        point, _, tick = tv.observed_position(s, datetime.now(timezone.utc))
        return point, tick, s.state

    def destination_stamp(self):
        # A controller read takes time. An intervening pause or scrub by a
        # viewer must not turn a busy screen into an available one.
        state = self.state(self.target)
        require(state.state != "off", "other_tv_off")
        require(state.state in ("idle", "paused"), "target_in_use")
        attrs = state.attributes
        return (
            state.state,
            getattr(state, "last_changed", None),
            attrs.get("app_name"),
            attrs.get("media_content_id"),
            attrs.get("media_title"),
            attrs.get("media_position"),
            attrs.get("media_position_updated_at"),
        )

    async def routes(self):
        self.check()
        room = self.profiles[1].room
        panel = await savant.exchange(self.house, "panel-status", self.check)
        require(
            panel.get("status") == "ready"
            and panel.get("source") == "apple_tv"
            and not any(viewing.signals(panel, room).values()),
            "panel_not_ready",
        )
        self.check()
        reply = await savant.exchange(self.house, "view-status", self.check)
        require(reply.get("status") == "ready", "projection_not_ready")
        require(cinema.active(reply) == "apple_tv", "projection_not_ready")
        self.check()
        tv_audio.verify_identity(
            self.route, await tv_audio.http(self.route, tv_audio.DEVICE)
        )
        level = await tv_audio.read(self.route)
        if self.target.room == self.profiles[0].room:
            require(
                not level.muted and level.level <= self.route.ceiling, "check_volume"
            )
        self.check()

    async def send(self, service, *, source=False, **params):
        self.check()
        self.services(service)
        self.dispatched = True
        end = self.source if source else self.target
        await self.hass.services.async_call(
            "media_player",
            service,
            {"entity_id": end.player, **params},
            blocking=True,
            context=self.turn.assist.context.context,
        )

    def launchable(self, state):
        proof = self.house.movie_links.get(self.source.player)
        require(
            isinstance(proof, Proven)
            and proof.device == self.source.device
            and proof.program == self.key
            and 0 <= time.monotonic() - proof.at < AGE,
            "cue_same_film",
        )
        require(state.state == "idle", "target_in_use")
        video.installed(state, proof.app)
        flags = state.attributes.get("supported_features")
        require(
            isinstance(flags, int)
            and not isinstance(flags, bool)
            and flags >= 0
            and flags & tv.SEEK,
            "seek_unavailable",
        )
        proof.uri()
        self.services("play_media")
        return proof

    async def open(self, proof):
        self.stage = "link"
        before = self.state(self.target)
        require(self.launchable(before) == proof)
        self.primary()
        await self.send(
            "play_media", media_content_type="url", media_content_id=proof.uri()
        )
        seen = False
        async with asyncio.timeout(5):
            while True:
                await asyncio.sleep(video.TITLE_INTERVAL)
                self.primary()
                state = self.state(self.target)
                app = state.attributes.get("app_name")
                if video.matches(proof.app, app):
                    seen = True
                elif seen or (app and app != before.attributes.get("app_name")):
                    raise Refusal("destination_changed")
                if state.state in ("paused", "playing"):
                    require(
                        video.exact(state, proof.app, proof.title, proof.year),
                        "different_movie",
                    )
                    require(identity(state) == proof.program, "different_movie")
                    sample = self.destination()
                    await self.routes()
                    current = self.destination(sample[2])
                    require(abs(current[0] - sample[0]) <= 3, "destination_changed")
                    return current
                require(state.state == "idle", "destination_changed")

    async def align(self, baseline):
        self.stage = "match"
        point, tick, mode = baseline
        here = self.primary()
        again = self.destination(mode)
        require(again[1] == tick and abs(again[0] - point) <= 1, "destination_changed")
        if abs(point - here) > 2:
            self.stage = "seek"
            await self.send("media_seek", seek_position=here)
            async with asyncio.timeout(WAIT):
                while True:
                    await asyncio.sleep(POLL)
                    self.primary()
                    point, observed, _ = self.destination(mode)
                    if observed == tick:
                        continue
                    require(
                        observed > tick and abs(point - here) <= 3, "seek_unconfirmed"
                    )
                    break
        if mode == "paused":
            self.stage = "resume"
            await self.routes()
            here = self.primary()
            point, _, _ = self.destination("paused")
            require(abs(point - here) <= 3, "changed")
            await self.send("media_play")
            async with asyncio.timeout(WAIT):
                while True:
                    await asyncio.sleep(POLL)
                    self.primary()
                    point, _, mode = self.destination()
                    if mode == "playing":
                        break
        self.stage = "verify"
        await self.routes()
        self.matched()
        self.done = True

    def matched(self):
        here = self.primary()
        point, _, _ = self.destination("playing")
        require(abs(point - here) <= 3, "position_unconfirmed")

    async def pause(self):
        self.stage = "pause"
        self.matched()
        await self.send("media_pause", source=True)
        async with asyncio.timeout(WAIT):
            while True:
                await asyncio.sleep(POLL)
                s = self.state(self.source)
                if s.state == "paused":
                    here = self.primary(after=True)
                    point, _, _ = self.destination("playing")
                    require(abs(point - here) <= 3, "position_unconfirmed")
                    self.paused = True
                    break
                self.matched()

    def receipt(self, status):
        out = dict(
            status=status,
            stage=self.stage,
            dispatched=self.dispatched,
            destination_verified=self.done,
            source_paused=self.paused,
            confirmed=status == "ok" and self.done and self.paused,
        )
        if self.place is not None:
            out["place_seconds"] = self.place
        return out

    async def run(self):
        keys = (
            self.source.player,
            self.source.remote,
            self.target.player,
            self.target.remote,
            "viewing:" + self.source.room,
            "viewing:" + self.target.room,
            "receiver:" + self.route.mac,
        )
        try:
            with self.house.reserve(keys):
                async with asyncio.timeout(11.9):
                    self.primary()
                    initial = self.destination_stamp()
                    self.stage = "route"
                    await self.routes()
                    require(self.destination_stamp() == initial, "destination_changed")
                    self.primary()
                    self.stage = "destination"
                    dest = self.state(self.target)
                    require(dest.state in ("idle", "paused"), "target_in_use")
                    self.services("media_seek", "media_play")
                    if self.moving:
                        self.services("media_pause")
                    if dest.state == "idle":
                        point = await self.open(self.launchable(dest))
                    else:
                        point = self.destination("paused")
                    await self.align(point)
                    if self.moving:
                        await self.pause()
                    self.stage = "complete"
                    return self.receipt("ok")
        except Refusal as e:
            reason = e.data.get("status", "changed")
        except Exception:
            reason = "unconfirmed" if self.dispatched else "unavailable"
        if reason in ("source_changed", "changed", "no_playback", "unknown_movie"):
            self.paused = False
            self.place = None
        if self.paused and not self.moving:
            try:
                self.primary()
            except Exception:
                self.paused = False
        if self.done and self.stage == "pause":
            try:
                self.destination("playing")
            except Exception:
                self.done = False
        return self.receipt(reason if reason != "ok" else "unconfirmed")


async def execute(turn, args):
    require(
        set(args) in ({"action"}, {"action", "room"})
        and args.get("action") == "move_movie",
        "invalid",
    )
    op = Transfer(turn)
    if "room" in args:
        room, player, remote = tv.resolve(
            turn.house, dict(action="status", room=args["room"])
        )
        require(
            (room, player, remote)
            == (op.target.room, op.target.player, op.target.remote),
            "wrong_room",
        )
    return await op.run()
