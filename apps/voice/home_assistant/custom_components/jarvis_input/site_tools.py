"""Resolve local registry entries on demand without exposing an HA service surface."""

import asyncio

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .household import Household, UnsupportedMedia


def get_lights(hass):
    areas = ar.async_get(hass)
    devices = dr.async_get(hass)
    for entry in er.async_get(hass).entities.values():
        eid = entry.entity_id
        if (
            entry.disabled_by
            or entry.platform != "lutron"
            or not eid.startswith("light.")
        ):
            continue
        d = devices.async_get(entry.device_id) if entry.device_id else None
        area_id = entry.area_id or (d.area_id if d else None)
        area = areas.async_get_area(area_id) if area_id else None
        if area is None:
            continue
        label = (
            entry.name
            or (d.name_by_user or d.name if d else None)
            or entry.original_name
            or "Unnamed control"
        )
        state = hass.states.get(eid)
        yield (
            area.name,
            label,
            state.state
            if state and not state.attributes.get("restored")
            else "unknown",
        )


def get_players(hass, allowed):
    reg = er.async_get(hass)
    players = {}
    for eid, label in allowed.items():
        e = reg.async_get(eid)
        if (
            e
            and not e.disabled_by
            and e.platform == "sonos"
            and eid.startswith("media_player.")
        ):
            current = hass.states.get(eid)
            players[eid] = (
                label,
                current if current and not current.attributes.get("restored") else None,
            )
    return players


def observed(before, after, service):
    if not after or not before or after.attributes.get("restored"):
        return False
    if service == "media_pause":
        return after.state == "paused"
    if service == "media_stop":
        return after.state in {"paused", "idle"}
    if after.state != "playing":
        return False
    if service == "media_play" or before.state != "playing":
        return True
    return any(
        after.attributes.get(k) and before.attributes.get(k) != after.attributes.get(k)
        for k in ("media_content_id", "media_title", "queue_position")
    )


def tool_set(hass, policy, check, reserve=None):
    async def act(eid, service, data):
        if reserve is None:
            return await perform(eid, service, data)
        with reserve((eid,)):
            return await perform(eid, service, data)

    async def perform(eid, service, data):
        check()
        before = hass.states.get(eid)
        # A radio start can look paused for several seconds. Leave headroom
        # for the reply inside the paired channel's four-second dispatch limit.
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 3.5
        try:
            await hass.services.async_call(
                "media_player", service, {"entity_id": eid, **data}, blocking=True
            )
        except HomeAssistantError as exc:
            fields = exc.translation_placeholders or {}
            if (
                service == "play_media"
                and exc.translation_domain == "sonos"
                and str(fields.get("error_code")) == "714"
            ):
                raise UnsupportedMedia from exc
            raise
        # Check the player state. Never retry a possibly successful service call.
        if service != "play_media":
            deadline = min(deadline, loop.time() + 1.0)
        while True:
            if observed(before, hass.states.get(eid), service):
                return True
            remaining = deadline - loop.time()
            if remaining <= 0:
                return False
            await asyncio.sleep(min(0.1, remaining))

    return Household(
        policy["room"],
        lambda: get_lights(hass) if policy.get("lights") is True else (),
        lambda: get_players(hass, policy.get("players", {})),
        act,
        stations=policy.get("stations", {}),
        fallback=policy.get("fallback"),
        allow_playback=policy.get("playback") is True,
    )
