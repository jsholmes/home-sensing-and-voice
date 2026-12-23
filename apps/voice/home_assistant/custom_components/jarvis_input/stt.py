"""STT transport for a single paired, local-wake satellite."""

import asyncio
import logging
import re

from homeassistant.components import stt
from homeassistant.components.assist_pipeline.runtime import (
    KEY_ASSIST_PIPELINE,
    DeviceAudioQueue,
)
from homeassistant.helpers import entity_registry as er
from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.client import AsyncTcpClient

from .gate import PairError, paired_frames

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([PairedInput(entry)])


class PairedInput(stt.SpeechToTextEntity):
    _attr_name = "Jarvis Paired Input"
    supported_languages = ["en"]
    supported_formats = [stt.AudioFormats.WAV]
    supported_codecs = [stt.AudioCodecs.PCM]
    supported_bit_rates = [stt.AudioBitRates.BITRATE_16]
    supported_sample_rates = [stt.AudioSampleRates.SAMPLERATE_16000]
    supported_channels = [stt.AudioChannels.CHANNEL_MONO]

    def __init__(self, entry):
        self.config = entry.data
        self._attr_unique_id = f"{entry.entry_id}-paired-input"

    def _check_site(self):
        cfg = self.config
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
        try:
            self._check_site()
            cfg = self.config
            ctx = {k: cfg[k] for k in ("device_id", "satellite_id")}
            runtime = self.hass.data[KEY_ASSIST_PIPELINE]
            async with (
                asyncio.timeout(25),
                AsyncTcpClient(
                    cfg["host"], cfg["port"], connect_timeout=3, read_timeout=4
                ) as client,
            ):
                with paired_frames(
                    runtime, cfg, self.entity_id, DeviceAudioQueue
                ) as check:
                    await client.write_event(
                        Transcribe(language="en", context=ctx).event()
                    )
                    await client.write_event(AudioStart(16000, 2, 1).event())
                    async for frame in stream:
                        check(frame)
                        await client.write_event(AudioChunk(16000, 2, 1, frame).event())
                await client.write_event(AudioStop().event())
                result = await client.read_event()
                if result and Transcript.is_type(result.type):
                    ref = Transcript.from_event(result).text
                    if re.fullmatch("turn[0-9a-f]{32}", ref):
                        return stt.SpeechResult(ref, stt.SpeechResultState.SUCCESS)
                raise PairError("no turn")
        except Exception as exc:
            _LOGGER.warning("Paired input unavailable (%s)", type(exc).__name__)
            return stt.SpeechResult(None, stt.SpeechResultState.ERROR)
