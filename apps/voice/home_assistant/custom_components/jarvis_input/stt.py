"""STT transport for a single paired, local-wake satellite."""

import asyncio
import logging
import re
import time
from pathlib import Path

from homeassistant.components import stt
from homeassistant.components.assist_pipeline.runtime import (
    KEY_ASSIST_PIPELINE,
    DeviceAudioQueue,
)
from homeassistant.helpers import entity_registry as er
from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop

from . import DOMAIN, voice_area
from .gate import PairError, paired_frames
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
        self.pending = None
        self.current = None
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
            if self.intercom and self.intercom.replies.open:
                # The satellite's ask_question turn must end at STT. Keep its
                # entire stream outside the assistant, including on failure.
                self.pending = self.current = None
                self._check_site()
                await self.intercom.replies.capture(stream)
                return stt.SpeechResult("intercom", stt.SpeechResultState.SUCCESS)
            routed = (
                self.tls
                and self.house
                and self.policy.get("follow_device_area") is True
            )
            if routed:
                active = runtime.pipeline_runs._pipeline_runs.get(
                    cfg["pipeline_id"], {}
                )
                if len(active) != 1:
                    raise PairError("ambiguous source")
                run = next(iter(active.values()))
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
                ctx["temperature_area"] = voice_area.temperature_label(
                    room, self.policy
                )
            async with asyncio.timeout(25):
                with paired_frames(
                    runtime, cfg, self.entity_id, DeviceAudioQueue
                ) as check:
                    active = runtime.pipeline_runs._pipeline_runs[cfg["pipeline_id"]]
                    run = next(iter(active.values()))
                    debug = runtime.pipeline_debug.get(cfg["pipeline_id"], {}).get(
                        run.id
                    )
                    depth = 0
                    pending, self.pending = self.pending, None
                    if (
                        pending
                        and time.monotonic() < pending[0]
                        and getattr(pending[2], "origin", None) == origin
                    ):
                        _, depth, previous = pending
                        # Music may have started after HA was given the continuation flag.
                        if previous.suppress_listening or not debug:
                            return stt.SpeechResult("", stt.SpeechResultState.SUCCESS)
                    self.current = None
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
                    tools = tool_set(self.hass, policy, check_origin)
                    if self.house:

                        def check_current():
                            if self.current is not tools:
                                raise PairError("turn expired")
                            check_origin()

                        house = (
                            self.house.for_origin(policy, check_origin)
                            if routed
                            else self.house
                        )
                        tools = HouseholdTurn(house, tools, run.context, check_current)
                        tools.origin = origin
                    self.current = tools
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
                        self.pending = time.monotonic() + 90, depth + 1, tools

                    def arm():
                        if self.current is not tools or tools.suppress_listening:
                            return False
                        check_origin()
                        # Depth 2 represents any subsequent continuation. It
                        # never wraps back to a fresh (ungated) wake.
                        self.pending = time.monotonic() + 90, min(depth + 1, 2), tools
                        return True

                    async def dispatch(name, args):
                        if self.current is not tools:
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
