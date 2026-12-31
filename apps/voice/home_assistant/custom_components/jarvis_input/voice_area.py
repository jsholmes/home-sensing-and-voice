"""Bind one turn to its verified Voice PE and HA area. No fallback to a previous room."""

import re

from .gate import PairError
from .home_graph import canonical
from .home_model import HERE, WORLD, normalize


def area_name(hass, device_id, satellite_id, aliases):
    from homeassistant.helpers import area_registry as ar
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    device = dr.async_get(hass).async_get(device_id)
    satellite = er.async_get(hass).async_get(satellite_id)
    if (
        not device
        or device.disabled_by
        or device.manufacturer != "Nabu Casa"
        or device.model != "Home Assistant Voice PE"
        or not satellite
        or satellite.platform != "esphome"
        or satellite.disabled_by
        or satellite.device_id != device_id
        or not satellite_id.startswith("assist_satellite.")
    ):
        raise PairError("unverified satellite")
    if satellite.area_id and device.area_id and satellite.area_id != device.area_id:
        return ""
    area_id = device.area_id or satellite.area_id
    area = ar.async_get(hass).async_get_area(area_id) if area_id else None
    if not area:
        return ""
    room = canonical(area.name, aliases)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 '-]{0,47}", room) or normalize(
        room
    ) in HERE | WORLD | {"", "home", "whole home", "everything"}:
        return ""
    return room


def source(hass, run, cfg, policy):
    """Only the pinned device or a commissioned PE explicitly assigned this pipeline."""
    device, satellite = run.device_id, run.satellite_id
    if not device or not satellite:
        raise PairError("missing source")
    room = area_name(hass, device, satellite, policy.get("room_aliases", {}))
    if (device, satellite) != (cfg["device_id"], cfg["satellite_id"]):
        if policy.get("assigned_voice_pe") is not True or not room:
            raise PairError("not paired")
        from homeassistant.components.assist_satellite.const import DATA_COMPONENT

        peer = hass.data[DATA_COMPONENT].get_entity(satellite)
        if (
            not peer
            or not peer.available
            or peer._resolve_pipeline() != cfg["pipeline_id"]
        ):
            raise PairError("unassigned assistant")
    return device, satellite, room


def related_labels(room, labels):
    """Bounded names for a local suite. No device lists, states or implied actions."""
    if not room or " " not in room:
        return []
    prefix = room.rsplit(" ", 1)[0].casefold()
    suffixes = {
        "bedroom",
        "bathroom",
        "bath",
        "hallway",
        "hall",
        "closet",
        "suite",
        "bed",
    }
    if room.rsplit(" ", 1)[1].casefold() not in suffixes:
        return []
    return sorted(
        {
            name
            for name in labels
            if isinstance(name, str)
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 '-]{0,47}", name)
            and name.casefold() != room.casefold()
            and name.rsplit(" ", 1)[0].casefold() == prefix
            and name.rsplit(" ", 1)[-1].casefold() in suffixes
        }
    )[:6]


def suite_rooms(hass, room, policy):
    if not room or " " not in room:
        return []
    try:
        from homeassistant.helpers import area_registry as ar

        areas = ar.async_get(hass).async_list_areas()
        return related_labels(
            room, (canonical(a.name, policy.get("room_aliases", {})) for a in areas)
        )
    except (ImportError, AttributeError, TypeError, ValueError):
        return []


def temperature_label(room, policy):
    if not room:
        return ""
    aliases = policy.get("room_aliases", {})
    labels = policy.get("room_readings", {}).get("files", {})
    matches = [k for k in labels if normalize(canonical(k, aliases)) == normalize(room)]
    return matches[0] if len(matches) == 1 else ""
