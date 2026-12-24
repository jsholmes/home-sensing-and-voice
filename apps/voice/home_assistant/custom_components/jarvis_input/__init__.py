"""One operator-selected input, without a second microphone subscription."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

DOMAIN = "jarvis_input"
PLATFORMS = (Platform.STT,)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok and (house := hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)):
        house.active = False
        house.review.pending = None
    return ok
