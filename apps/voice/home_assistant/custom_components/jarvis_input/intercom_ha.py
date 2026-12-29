"""Opt-in intercom for commissioned ESPHome Voice PE satellites."""

import asyncio
import json
import logging
import re
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from aiohttp import web
from homeassistant.auth.permissions.const import POLICY_CONTROL
from homeassistant.components import frontend, panel_custom
from homeassistant.components.assist_pipeline.const import (
    CONF_DEBUG_RECORDING_DIR,
    DATA_CONFIG,
)
from homeassistant.components.assist_pipeline.runtime import (
    KEY_ASSIST_PIPELINE,
    DeviceAudioQueue,
)
from homeassistant.components.assist_satellite.const import DATA_COMPONENT
from homeassistant.components.http import (
    KEY_HASS_USER,
    HomeAssistantView,
    StaticPathConfig,
)
from homeassistant.core import Context, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event

from . import MIC_KEY
from .household import speech_gate
from .intercom import MAX_ROOMS, SECOND, Hub, Room, message_wav
from .intercom_reply import Replies

_LOGGER = logging.getLogger(__name__)
KEY = "jarvis_intercom.local"
PANEL = "intercom"
BUNDLE = Path(__file__).with_name("intercom.js")


def load_config(folder):
    path = folder / "intercom.json"
    if not path.is_file():
        return None
    if path.stat().st_mode & 0o077:
        raise ValueError("private configuration required")
    cfg = json.loads(path.read_text())
    if cfg.get("enabled") is not True:
        return None
    rooms = cfg["rooms"]
    if not (1 <= len(rooms) <= MAX_ROOMS and cfg.get("user_id")):
        raise ValueError("invalid site")
    for k, r in rooms.items():
        if (
            not re.fullmatch("[a-z0-9_-]{1,48}", k)
            or k == "all"
            or not r["name"].strip()
        ):
            raise ValueError("invalid room")
        for field, domain in (
            ("satellite", "assist_satellite"),
            ("player", "media_player"),
            ("button", "event"),
            ("mute", "switch"),
        ):
            if not r[field].startswith(domain + "."):
                raise ValueError("invalid endpoint")
    if len({r["device"] for r in rooms.values()}) != len(rooms):
        raise ValueError("duplicate device")
    mode = cfg["mode"]
    if mode not in ("send", "button", "chime"):
        raise ValueError("mode")
    prompt = None
    if mode != "send":
        prompt = (folder / f"intercom-{mode}.pcm").read_bytes()
        if (
            not SECOND // 2 <= len(prompt) <= 5 * SECOND
            or len(prompt) % 2
            or not any(prompt)
        ):
            raise ValueError("missing spoken notice")
    return cfg, prompt


@asynccontextmanager
async def media(clip):
    """Only the local ESPHome FFmpeg proxy fetches this short-lived WAV."""
    path = "/" + secrets.token_hex(24) + ".wav"
    fetched = asyncio.Event()

    async def get(request):
        if request.method == "GET":
            fetched.set()
        return web.Response(
            body=clip, content_type="audio/wav", headers={"Cache-Control": "no-store"}
        )

    app = web.Application()
    app.router.add_get(path, get)
    runner = web.AppRunner(app, access_log=None, shutdown_timeout=1)
    await runner.setup()
    try:
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = runner.addresses[0][1]
        yield f"http://127.0.0.1:{port}{path}", fetched
    finally:
        await runner.cleanup()


class Intercom:
    def __init__(self, paired, cfg, prompt):
        self.paired, self.hass = paired, paired.hass
        self.cfg, self.prompt = cfg, prompt
        self.user_id = cfg["user_id"]
        self.runtime = self.hass.data[KEY_ASSIST_PIPELINE]
        self.replies = Replies(
            self.runtime,
            paired.config["pipeline_id"],
            paired.entity_id,
            DeviceAudioQueue,
            speech_gate,
        )
        self.hub = Hub(self.rooms, self.play, self.spawn, cfg["mode"])
        self.claims = set()
        self.active = True

    def spawn(self, coro):
        return self.paired.entry.async_create_background_task(
            self.hass, coro, "intercom"
        )

    def permitted(self, user):
        return bool(
            self.active
            and user
            and user.is_active
            and user.is_admin
            and user.id == self.user_id
            and all(
                user.permissions.check_entity(r["satellite"], POLICY_CONTROL)
                for r in self.cfg["rooms"].values()
            )
        )

    def satellite(self, r):
        return self.hass.data[DATA_COMPONENT].get_entity(r["satellite"])

    def state(self, r, *, own=False):
        reg = er.async_get(self.hass)
        device = dr.async_get(self.hass).async_get(r["device"])
        if (
            not device
            or device.disabled_by
            or device.model != "Home Assistant Voice PE"
            or device.manufacturer != "Nabu Casa"
        ):
            return "missing"
        for field in ("satellite", "player", "mute", "button"):
            row = reg.async_get(r[field])
            if (
                not row
                or row.disabled_by
                or row.device_id != r["device"]
                or row.platform != "esphome"
            ):
                return "missing"
        sat = self.satellite(r)
        if not sat or not sat.available:
            return "offline"
        if self.hub.mode != "send" and (
            self.hass.data.get(DATA_CONFIG, {}).get(CONF_DEBUG_RECORDING_DIR)
            or sat._resolve_pipeline() != self.paired.config["pipeline_id"]
        ):
            return "unpaired"
        player = self.hass.states.get(r["player"])
        if not player or player.state in ("unknown", "unavailable"):
            return "offline"
        if (
            player.attributes.get("is_volume_muted")
            or player.attributes.get("volume_level", 1) == 0
        ):
            return "muted"
        if not self.hass.states.is_state(r["mute"], "off"):
            return "muted"
        if (
            not own
            and r["device"] in self.claims
            or not self.hass.states.is_state(r["satellite"], "idle")
            or player.state not in ("idle", "off", "paused", "standby")
            or sat._is_announcing
            or getattr(sat, "_pipeline_task", None) is not None
            or getattr(sat, "_ask_question_future", None) is not None
            or r["device"] in self.runtime.device_audio_queues
        ):
            return "busy"
        return "ready"

    def rooms(self):
        for key, r in self.cfg["rooms"].items():
            try:
                state = self.state(r)
            except (KeyError, AttributeError, ValueError, RuntimeError) as err:
                _LOGGER.warning("Intercom room check failed (%s)", type(err).__name__)
                state = "unavailable"
            title = r["name"]
            if self.paired.policy.get("follow_device_area") is True:
                from .voice_area import area_name

                try:
                    title = area_name(
                        self.hass,
                        r["device"],
                        r["satellite"],
                        self.paired.policy.get("room_aliases", {}),
                    )
                except ValueError:
                    title = ""
                if not title:
                    title, state = "Unassigned", "unavailable"
            yield Room(key, title, state)

    async def accept(self, leg, r):
        """Never turn an ordinary single press into intercom audio."""
        pressed = asyncio.Event()

        @callback
        def changed(event):
            state = event.data.get("new_state")
            if state and state.attributes.get("event_type") == "double_press":
                pressed.set()

        stop = async_track_state_change_event(self.hass, [r["button"]], changed)
        leg.phase = "ringing"
        try:
            async with asyncio.timeout(14):
                while not leg.closed.is_set():
                    try:
                        await asyncio.wait_for(pressed.wait(), 0.2)
                        break
                    except TimeoutError:
                        pass
        except TimeoutError:
            leg.phase = "quiet"
            return False
        finally:
            stop()
        # The physical acknowledgement starts just AFTER the button event.
        # Give its state change time to arrive, then wait for playback to end.
        # Always repeat the full safety checks in announce before accepting.
        if leg.closed.is_set():
            return False
        await asyncio.sleep(0.45)
        try:
            async with asyncio.timeout(2.5):
                while not leg.closed.is_set():
                    if not self.hass.states.is_state(r["player"], "playing"):
                        return True
                    await asyncio.sleep(0.05)
        except TimeoutError:
            leg.phase = "busy"
        return False

    async def play(self, leg, pcm):
        r = self.cfg["rooms"][leg.room.key]
        if r["device"] in self.claims or leg.closed.is_set():
            leg.phase = "busy"
            return
        self.claims.add(r["device"])
        try:
            button = leg.reply and self.hub.mode == "button"
            clip = message_wav(
                pcm, self.prompt if leg.reply else None, listen=not button
            )
            if not await self.announce(leg, r, clip, leg.reply and not button):
                return
            if button and await self.accept(leg, r):
                await self.announce(leg, r, message_wav(b"", b"", intro=False), True)
        except Exception as err:  # noqa: BLE001 - redact all third-party errors at this boundary
            _LOGGER.warning("Intercom turn failed (%s)", type(err).__name__)
            leg.phase = "failed"
        finally:
            self.claims.discard(r["device"])

    async def announce(self, leg, r, clip, ask):
        async with media(clip) as (url, fetched):
            user = await self.hass.auth.async_get_user(self.user_id)
            if not self.permitted(user) or leg.closed.is_set():
                leg.phase = "cancelled"
                return False
            self.paired._check_site()
            state = self.state(r, own=True)
            if state != "ready":
                leg.phase = state
                return False
            sat = self.satellite(r)
            sat.async_set_context(Context(user_id=user.id))
            if ask:

                def allowed():
                    return bool(
                        fetched.is_set()
                        and self.active
                        and self.hass.states.is_state(r["mute"], "off")
                        and self.satellite(r) is sat
                        and getattr(sat, "_ask_question_future", None) is not None
                        and sat._resolve_pipeline() == self.paired.config["pipeline_id"]
                    )

                with self.replies.invite(r["device"], r["satellite"], leg, allowed):
                    await sat.async_internal_ask_question(
                        question_media_id=url, preannounce=False
                    )
            else:
                await sat.async_internal_announce(media_id=url, preannounce=False)
                if not leg.reply:
                    leg.phase = "sent"
            if not fetched.is_set():
                raise ValueError("speaker did not fetch the announcement")
            return True

    def close(self):
        self.active = False
        self.hub.close()
        if self.hass.data.get(KEY) is self:
            self.hass.data.pop(KEY)
            frontend.async_remove_panel(self.hass, PANEL)


class IntercomView(HomeAssistantView):
    url = "/api/jarvis_intercom"
    name = "api:jarvis_intercom"
    requires_auth = True

    async def post(self, request):
        from homeassistant.components.http import KEY_HASS

        state = request.app[KEY_HASS].data.get(KEY)
        user = request[KEY_HASS_USER]
        if not state or not state.permitted(user):
            raise web.HTTPForbidden
        if (
            request.content_type != "application/json"
            or (request.content_length or 0) > 660000
        ):
            raise web.HTTPBadRequest
        try:
            data = await request.json()
            if type(data) is not dict:
                raise web.HTTPBadRequest
            if not state.permitted(user):
                raise web.HTTPForbidden
            owner = ("panel", user.id)
            endpoint = state.hass.data.get(MIC_KEY)
            if str(data.get("op")).startswith("mic_"):
                if not endpoint or (data.get("op") == "mic_open" and state.hub.active):
                    raise web.HTTPConflict
                result = endpoint.signal(owner, data)
            else:
                result = state.hub.handle(owner, data)
                if data.get("op") == "rooms":
                    result["native"] = bool(endpoint)
        except (ValueError, TypeError, KeyError):
            raise web.HTTPBadRequest from None
        return web.json_response(result, headers={"Cache-Control": "no-store"})


async def setup_if_configured(paired):
    hass = paired.hass
    folder = Path(hass.config.path(".jarvis_paired"))
    config = await hass.async_add_executor_job(load_config, folder)
    if not config:
        return
    cfg, prompt = config
    station = Intercom(paired, cfg, prompt)
    if (
        not station.permitted(await hass.auth.async_get_user(station.user_id))
        or KEY in hass.data
    ):
        raise ValueError("unauthorized")
    if not hass.data.get(KEY + ".assets"):
        await hass.http.async_register_static_paths(
            [StaticPathConfig("/jarvis_intercom/client.js", str(BUNDLE), False)]
        )
        hass.http.register_view(IntercomView)
        hass.data[KEY + ".assets"] = True
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL,
        webcomponent_name="house-intercom",
        sidebar_title="Intercom",
        sidebar_icon="mdi:bullhorn-outline",
        require_admin=True,
        module_url="/jarvis_intercom/client.js?v=2",
        config={"secure_url": cfg.get("secure_url", "")},
    )
    hass.data[KEY] = station
    paired.intercom = station
    paired.entry.async_on_unload(station.close)
    _LOGGER.info("Intercom panel ready")
