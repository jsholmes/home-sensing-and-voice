"""Limit setup to a single unambiguous, existing ESPHome and Jarvis pair."""

import probatio
from homeassistant.components.assist_pipeline import async_get_pipelines
from homeassistant.config_entries import ConfigFlow
from homeassistant.helpers import entity_registry as er

from . import DOMAIN


def existing_pair(hass):
    registry = er.async_get(hass)
    satellites = [
        item
        for item in registry.entities.values()
        if item.entity_id.startswith("assist_satellite.")
        and item.platform == "esphome"
        and item.device_id
        and not item.disabled_by
    ]
    if len(satellites) != 1:
        return None
    satellite = satellites[0]
    candidates = []
    for pipeline in async_get_pipelines(hass):
        if (
            pipeline.stt_engine != "stt.jarvis_input"
            or pipeline.tts_engine != "tts.jarvis_voice"
            or pipeline.conversation_engine != "conversation.jarvis_realtime"
            or pipeline.prefer_local_intents
        ):
            continue
        ids = (pipeline.stt_engine, pipeline.tts_engine, pipeline.conversation_engine)
        entities = [registry.async_get(eid) for eid in ids]
        if not all(
            e and not e.disabled_by and e.platform == "wyoming" for e in entities
        ):
            continue
        services = {e.config_entry_id for e in entities}
        if len(services) != 1:
            continue
        service = hass.config_entries.async_get_entry(services.pop())
        if not service or service.domain != "wyoming" or service.disabled_by:
            continue
        candidates.append(
            {
                "satellite_id": satellite.entity_id,
                "device_id": satellite.device_id,
                "pipeline_id": pipeline.id,
                "service_id": service.entry_id,
                "host": service.data["host"],
                "port": service.data["port"],
            }
        )
    return candidates[0] if len(candidates) == 1 else None


class JarvisInputFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        pair = existing_pair(self.hass)
        if not pair:
            return self.async_abort(reason="ambiguous_pair")
        if user_input is None:
            self._proposal = pair
            return self.async_show_form(
                step_id="user",
                data_schema=probatio.Schema({}),
                description_placeholders={"satellite": pair["satellite_id"]},
            )
        if pair != getattr(self, "_proposal", None):
            return self.async_abort(reason="ambiguous_pair")
        await self.async_set_unique_id(pair["device_id"])
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title="Jarvis Paired Input", data=pair)
