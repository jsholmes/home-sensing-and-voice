"""Limit setup to a single unambiguous, existing ESPHome and Jarvis pair."""

import asyncio
import re

import probatio
from homeassistant.components.assist_pipeline import async_get_pipelines
from homeassistant.components.http import current_request
from homeassistant.config_entries import ConfigFlow, OptionsFlow
from homeassistant.core import Context, callback
from homeassistant.helpers import entity_registry as er

from . import DOMAIN
from .home_model import Refusal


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

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return ReviewFlow()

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


class ReviewFlow(OptionsFlow):
    """Admin must see and authorize this exact pending plan in Home Assistant."""

    async def async_step_init(self, user_input=None):
        request = current_request.get()
        user = request.get("hass_user") if request is not None else None
        if not user or not user.is_admin:
            return self.async_abort(reason="admin_required")
        house = self.hass.data.get(DOMAIN, {}).get(self.config_entry.entry_id)
        pending = house.review.get() if house and house.active else None
        if not pending:
            return self.async_abort(reason="no_request")
        code, _, steps, _ = pending
        if user_input is None:
            self._seen = (user.id, code)
            # Escape markdown in integration-provided names.
            details = "\n\n".join(
                re.sub(r"([\\\x60*_\[\]<>!#|])", r"\\\1", step.describe())
                for step in steps
            )
            return self.async_show_form(
                step_id="init",
                description_placeholders={"summary": details},
                data_schema=probatio.Schema(
                    {probatio.Required("approve", default=False): bool}
                ),
            )
        if getattr(self, "_seen", None) != (user.id, code):
            return self.async_abort(reason="changed")
        try:
            async with asyncio.timeout(8):
                result = await house.decide(
                    code, user_input.get("approve") is True, Context(user_id=user.id)
                )
            status = result["status"]
        except Refusal as exc:
            status = exc.data["status"]
        except Exception:
            status = "unconfirmed"
        if status not in {"declined", "ok", "changed", "partial", "sent"}:
            status = "unconfirmed"
        return self.async_abort(reason=status)
