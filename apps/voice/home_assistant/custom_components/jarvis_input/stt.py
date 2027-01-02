"""STT transport for independently verified local-wake satellites."""

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path

from homeassistant.components import stt
from homeassistant.components.assist_pipeline.runtime import (
    KEY_ASSIST_PIPELINE,
    DeviceAudioQueue,
)
from homeassistant.helpers import entity_registry as er
from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop

from . import DOMAIN, voice_area, viewing
from .gate import PairError, identify, paired_frames
from .home_runtime import House, HouseholdTurn
from .household import speech_gate
from .link import Channel, load_policy
from .room_readings import snapshot
from .site_tools import tool_set

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, entry, async_add_entities):
    policy = await hass.async_add_executor_job(
        load_policy, Path(hass.config.path(".jarvis_paired")), entry.data
    )
    paired = PairedInput(entry, policy)
    if paired.tls and paired.policy.get("native_assist") is True:
        from homeassistant.helpers.start import async_at_started

        from .readiness import report

        house = House(hass, paired.policy, paired._check_site)
        from homeassistant.helpers.storage import Store
        from .light_memory import Book

        house.lighting = Book(
            Store(
                hass,
                1,
                f"jarvis_input.lights.{entry.entry_id}",
                private=True,
                atomic_writes=True,
            )
        )
        from .movie_levels import Preferences

        house.movie_levels = Preferences(
            Store(
                hass,
                1,
                f"jarvis_input.movie_levels.{entry.entry_id}",
                private=True,
                atomic_writes=True,
            )
        )
        from .exit_path import Paths

        house.paths = Paths(
            Store(
                hass,
                1,
                f"jarvis_input.paths.{entry.entry_id}",
                private=True,
                atomic_writes=True,
            )
        )
        paired.house = house
        hass.data.setdefault(DOMAIN, {})[entry.entry_id] = house

        async def ready(core):
            if house.active:
                try:
                    from .intercom_ha import setup_if_configured

                    await setup_if_configured(paired)
                except Exception as exc:
                    _LOGGER.error("Intercom unavailable (%s)", type(exc).__name__)
                await report(house)

        entry.async_on_unload(async_at_started(hass, ready))
    async_add_entities([paired])


@dataclass
class Conversation:
    current: object = None
    pending: tuple | None = None


async def prepend(first, source):
    yield first
    async for frame in source:
        yield frame


class PairedInput(stt.SpeechToTextEntity):
    _attr_name = "Jarvis Paired Input"
    supported_languages = ["en"]
    supported_formats = [stt.AudioFormats.WAV]
    supported_codecs = [stt.AudioCodecs.PCM]
    supported_bit_rates = [stt.AudioBitRates.BITRATE_16]
    supported_sample_rates = [stt.AudioSampleRates.SAMPLERATE_16000]
    supported_channels = [stt.AudioChannels.CHANNEL_MONO]

    def __init__(self, entry, setup=None):
        self.entry = entry
        self.policy, self.tls = setup or ({}, None)
        self.conversations = {}
        self.house = None
        self.intercom = None
        self.config = entry.data
        self._attr_unique_id = f"{entry.entry_id}-paired-input"

    def _check_site(self, cfg=None):
        cfg = cfg or self.config
        service = self.hass.config_entries.async_get_entry(cfg["service_id"])
        satellite = er.async_get(self.hass).async_get(cfg["satellite_id"])
        if (
            not satellite
            or satellite.disabled_by
            or satellite.platform != "esphome"
            or satellite.device_id != cfg["device_id"]
            or not service
            or service.disabled_by
            or service.domain != "wyoming"
            or service.data.get("host") != cfg["host"]
            or service.data.get("port") != cfg["port"]
        ):
            raise PairError("check pairing")

    async def async_process_audio_stream(self, metadata, stream):
        channel = Channel()
        handed_off = False
        try:
            cfg = self.config
            runtime = self.hass.data[KEY_ASSIST_PIPELINE]
            routed = (
                self.tls
                and self.house
                and self.policy.get("follow_device_area") is True
            )
            selected = first = None
            if routed:
                stream = aiter(stream)
                selected, first = await identify(
                    runtime, cfg, self.entity_id, DeviceAudioQueue, stream
                )
            if selected is None and self.intercom and self.intercom.replies.open:
                # Never send STT-only replies to the model. The intercom has
                # its own separate per-device frame witness.
                for invited in self.intercom.replies.open:
                    state = self.conversations.pop(invited, None)
                    if state:
                        state.current = state.pending = None
                self._check_site()
                await self.intercom.replies.capture(
                    prepend(first, stream) if routed else stream
                )
                return stt.SpeechResult("intercom", stt.SpeechResultState.SUCCESS)
            if routed:
                if selected is None:
                    raise PairError("unwitnessed source")
                run = selected
                origin = voice_area.source(self.hass, run, cfg, self.policy)
                device, satellite, room = origin
                cfg = {**cfg, "device_id": device, "satellite_id": satellite}
            else:
                origin = None

            def check_origin():
                self._check_site(cfg)
                if routed and (
                    not self.house.active
                    or voice_area.source(self.hass, run, self.config, self.policy)
                    != origin
                ):
                    raise PairError("source changed")

            check_origin()
            ctx = {k: cfg[k] for k in ("device_id", "satellite_id")}
            if routed:
                ctx["voice_area"] = room
                ctx["room_plan_version"] = 1
                suite = voice_area.suite_rooms(self.hass, room, self.policy)
                if suite:
                    ctx["related_rooms"] = suite
                if room and self.policy.get("playback") is True:
                    if self.policy.get("lights") is True:
                        ctx["lighting_version"] = 1
                        ctx["scoped_lights_version"] = 1
                    ctx["room_media_version"] = 1
                    ctx["room_program_version"] = 1
                    ctx["combined_control_version"] = 1
                    if getattr(self.policy.get("tv_audio"), "room", None) == room:
                        ctx["tv_volume_version"] = 1
                    if version := viewing.version(self.policy, origin):
                        from . import movie_handoff

                        if movie_handoff.enabled(self.policy, origin):
                            ctx["movie_move_version"] = 1
                        ctx["tv_position_version"] = 1
                        ctx["viewing_version"] = version
                        if version == 3 and ctx.get("tv_volume_version") == 1:
                            ctx["receiver_version"] = 1
                        if version == 3 and self.policy.get("lights") is True:
                            if ctx.get("tv_volume_version") == 1:
                                ctx["exit_path_version"] = 1
                                ctx["movie_volume_version"] = 1
                            ctx["movie_night_version"] = 1
                            ctx["watch_goal_version"] = 1
                ctx["temperature_area"] = voice_area.temperature_label(
                    room, self.policy
                )
            async with asyncio.timeout(25):
                with paired_frames(
                    runtime, cfg, self.entity_id, DeviceAudioQueue, selected
                ) as check:
                    active = runtime.pipeline_runs._pipeline_runs[cfg["pipeline_id"]]
                    run = selected or next(iter(active.values()))
                    state = self.conversations.setdefault(
                        cfg["device_id"], Conversation()
                    )
                    debug = runtime.pipeline_debug.get(cfg["pipeline_id"], {}).get(
                        run.id
                    )
                    state.current = None
                    depth = 0
                    pending, state.pending = state.pending, None
                    if (
                        pending
                        and time.monotonic() < pending[0]
                        and getattr(pending[2], "origin", None) == origin
                    ):
                        _, depth, previous = pending
                        # Music may have started after HA was given the continuation flag.
                        if previous.suppress_listening or not debug:
                            return stt.SpeechResult("", stt.SpeechResultState.SUCCESS)
                    if self.tls:
                        ctx.update(
                            depth=depth,
                            can_listen=bool(debug)
                            and self.policy.get("followups") is True,
                            playback=self.policy.get("playback") is True,
                            native_assist=self.house is not None,
                            video_enabled=self.policy.get("video_enabled") is True,
                            rolling_followups=self.policy.get("rolling_followups")
                            is True,
                        )

                    async def verified():
                        if routed:
                            yield first
                        async for frame in stream:
                            check(frame)
                            yield frame

                    def speech_started():
                        return any(ev.type == "stt-vad-start" for ev in debug.events)

                    audio = (
                        speech_gate(verified(), speech_started) if depth else verified()
                    )
                    connected = False
                    async for frame in audio:
                        if not connected:
                            # A delayed music start may coincide with local VAD.
                            if depth and previous.suppress_listening:
                                return stt.SpeechResult(
                                    "", stt.SpeechResultState.SUCCESS
                                )
                            check_origin()
                            await channel.open(cfg, self.tls)
                            if self.tls and self.policy.get("room_readings"):
                                ctx["room_readings"] = await snapshot(
                                    self.hass.async_add_executor_job,
                                    self.policy["room_readings"],
                                )
                            await channel.write(
                                Transcribe(language="en", context=ctx).event()
                            )
                            await channel.write(AudioStart(16000, 2, 1).event())
                            connected = True
                        await channel.write(AudioChunk(16000, 2, 1, frame).event())
                    if not connected:
                        return stt.SpeechResult("", stt.SpeechResultState.SUCCESS)
                await channel.write(AudioStop().event())
                async with asyncio.timeout(4):
                    event = await channel.read()
                if not event or not Transcript.is_type(event.type):
                    raise PairError("no receipt")
                result = Transcript.from_event(event)
                ref = result.text
                if not re.fullmatch("turn[0-9a-f]{32}", ref):
                    raise PairError("no turn")
                if self.tls:
                    check_origin()
                    policy = (
                        dict(
                            self.policy,
                            room=room,
                            device_id=device,
                            satellite_id=satellite,
                        )
                        if routed
                        else self.policy
                    )
                    tools = tool_set(
                        self.hass,
                        policy,
                        check_origin,
                        self.house.reserve if self.house else None,
                    )
                    if self.house:

                        def check_current():
                            if state.current is not tools:
                                raise PairError("turn expired")
                            check_origin()

                        house = (
                            self.house.for_origin(policy, check_origin)
                            if routed
                            else self.house
                        )
                        tools = HouseholdTurn(house, tools, run.context, check_current)
                        tools.origin = origin
                    state.current = tools
                    rolling = (
                        ctx["can_listen"]
                        and ctx["rolling_followups"]
                        and (result.context or {}).get("rolling_followups") is True
                    )
                    if (
                        not rolling
                        and (result.context or {}).get("listen_again") is True
                        and ctx["can_listen"]
                        and depth < 2
                    ):
                        state.pending = time.monotonic() + 90, depth + 1, tools

                    def arm():
                        if state.current is not tools or tools.suppress_listening:
                            return False
                        check_origin()
                        # Depth 2 represents any subsequent continuation. It
                        # never wraps back to a fresh (ungated) wake.
                        state.pending = time.monotonic() + 90, min(depth + 1, 2), tools
                        return True

                    async def dispatch(name, args):
                        if state.current is not tools:
                            return {"status": "expired"}
                        check_origin()
                        return await tools.call(name, args)

                    self.entry.async_create_background_task(
                        self.hass,
                        channel.serve(ref, dispatch, arm if rolling else None),
                        "paired-tools",
                    )
                    handed_off = True
                return stt.SpeechResult(ref, stt.SpeechResultState.SUCCESS)
        except Exception as exc:
            _LOGGER.warning("Paired input unavailable (%s)", type(exc).__name__)
            return stt.SpeechResult(None, stt.SpeechResultState.ERROR)
        finally:
            if not handed_off:
                channel.close()
