"""One operator-selected input, without a second microphone subscription."""

import json
import logging
from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

DOMAIN = "jarvis_input"
PLATFORMS = (Platform.STT,)
MIC_KEY = "jarvis_intercom.phone"


def _phone_enabled(folder):
    path = folder / "intercom.json"
    if not path.is_file() or path.stat().st_mode & 0o077:
        return False
    config = json.loads(path.read_text())
    return config.get("enabled") is True and config.get("native_phone") is True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    try:
        if await hass.async_add_executor_job(
            _phone_enabled, Path(hass.config.path(".jarvis_paired"))
        ):
            await hass.config_entries.async_forward_entry_setups(
                entry, (Platform.CAMERA,)
            )
    except Exception as exc:  # noqa: BLE001 - keep the existing paired pipeline available
        logging.getLogger(__name__).warning(
            "Phone input unavailable (%s)", type(exc).__name__
        )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    platforms = PLATFORMS + ((Platform.CAMERA,) if MIC_KEY in hass.data else ())
    ok = await hass.config_entries.async_unload_platforms(entry, platforms)
    if ok and (house := hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)):
        house.active = False
        house.review.pending = None
    return ok
