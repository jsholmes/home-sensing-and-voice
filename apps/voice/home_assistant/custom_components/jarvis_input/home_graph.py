"""Translate live registry data into a narrow, on-demand household vocabulary."""

from __future__ import annotations

import math
import re

from .home_model import OFFLINE, Point, clean, normalize, number


def label(value):
    return clean(value).replace("Â°", "°").replace("Â·", "·")


def canonical(label_, aliases):
    return {normalize(k): v for k, v in aliases.items()}.get(normalize(label_), label_)


def classify(domain, platform, device_class, attrs, name):
    if platform == "intellicenter":
        if domain in {"switch", "water_heater", "binary_sensor", "cover"} or (
            domain == "sensor"
            and (device_class == "temperature" or normalize(name) == "system mode")
        ):
            return "pool"
        return None
    if domain == "light" and platform != "esphome":
        return "light"
    if domain == "switch" and platform == "lutron":
        if any(key in attrs for key in ("keypad", "led", "scene")):
            return None
        return "fan" if set(normalize(name).split()) & {"fan", "exhaust"} else "switch"
    if domain == "cover" and (
        platform == "lutron" or device_class in {"blind", "shade", "curtain", "shutter"}
    ):
        return "shade"
    if domain == "media_player" and platform == "sonos":
        return "speaker"
    if domain in {"scene", "camera", "fan", "weather", "climate"}:
        return domain
    if domain == "todo" and platform == "shopping_list":
        return "shopping"
    if domain == "binary_sensor":
        return {
            "occupancy": "occupancy",
            "motion": "motion",
            "connectivity": "network",
            "power": "outlet",
            "moisture": "alert",
            "problem": "alert",
            "smoke": "alert",
            "safety": "alert",
            "gas": "alert",
            "carbon_monoxide": "alert",
            "door": "opening",
            "window": "opening",
            "opening": "opening",
            "battery": "alert",
        }.get(device_class)
    if domain == "sensor":
        if device_class in {"power", "energy", "humidity", "temperature", "battery"}:
            return device_class
        if platform == "file" and normalize(name).endswith(" temperature"):
            return "temperature"
    return None


def as_point(
    *,
    eid,
    platform,
    room,
    name,
    friendly,
    device_class,
    state,
    attributes,
    aliases=(),
    identity="",
    exposed=False,
    house=False,
    rooms=None,
    players=None,
    keypad=None,
):
    """No arbitrary attributes, identifiers, camera frames, media titles or raw records."""
    domain = eid.partition(".")[0]
    platform = str(platform)
    a = attributes
    name = label(name) or label(friendly)
    friendly = label(friendly) or name
    kind = classify(domain, platform, device_class, a, name)
    if not kind or not name:
        return None
    attrs = {}
    original = label(room)
    room = (rooms or {}).get(normalize(original), original)
    names = [n for n in aliases if isinstance(n, str)]
    if original:
        names.append(f"{original} {name}")
    available = state is not None and not a.get("restored")
    value = label(state) if available else "unavailable"
    if not value:
        value = "unknown"
    allowed = bool(exposed or house)
    if kind == "pool":
        room = "Pool"
        name = name.replace("[Property Name]", "").strip()
        if domain == "water_heater":
            name += " heater"
            attrs["role"] = "heater"
        elif domain == "switch":
            attrs["role"] = "switch"
        elif domain == "cover":
            attrs["local_only"] = True
        else:
            attrs["role"] = "sensor"
        if device_class in {"problem", "cold"}:
            attrs["alert"] = True
    if kind == "speaker":
        room = (players or {}).get(eid, room or name)
        allowed = allowed and eid in (players or {})
        group = tuple(
            sorted(x for x in a.get("group_members") or () if isinstance(x, str))
        )
        attrs.update(group=group, grouped=len(group) > 1)
        if number(a.get("volume_level")):
            attrs["volume"] = round(a["volume_level"] * 100)
        if type(a.get("is_volume_muted")) is bool:
            attrs["muted"] = a["is_volume_muted"]
    if kind == "switch" and set(normalize(name).split()) & {
        "garbage",
        "disposal",
        "disposer",
        "grinder",
    }:
        attrs["local_only"] = True
    if kind == "scene" and keypad:
        attrs["keypad"] = label(keypad)
        names.extend((f"{keypad} {name}", f"{name} {keypad}"))
    if kind == "light":
        attrs["dimmable"] = bool(
            set(a.get("supported_color_modes") or ()) - {"onoff", "unknown"}
        )
        # The installed Lutron adapter registers only dimmable outputs as lights.
        # Keypad relays and switched outputs live in a separate domain.
        if (
            platform == "lutron"
            and attrs["dimmable"]
            and not a.get("entity_id")
            and isinstance(a.get("supported_features"), int)
            and a["supported_features"] & 32
        ):
            attrs["native_fade"] = True
        if a.get("entity_id"):
            attrs["grouped_light"] = True
        if number(a.get("brightness")):
            attrs["level"] = round(a["brightness"] * 100 / 255)
    if kind == "fan":
        attrs["speed"] = domain == "fan" and bool(a.get("supported_features", 0) & 1)
        if number(a.get("percentage")):
            attrs["speed_pct"] = a["percentage"]
    if kind == "shade":
        attrs["position"] = bool(a.get("supported_features", 0) & 4)
        if number(a.get("current_position")):
            attrs["position_pct"] = a["current_position"]
    if kind == "alert":
        attrs["alert"] = True
    if kind == "weather":
        for key in ("temperature", "humidity", "wind_speed"):
            if number(a.get(key)):
                attrs[key] = a[key]
        for key in ("temperature_unit", "wind_speed_unit"):
            if a.get(key):
                attrs[key] = label(a[key])
    if domain in {"climate", "water_heater"}:
        for key in ("temperature", "current_temperature", "min_temp", "max_temp"):
            if number(a.get(key)):
                attrs["target" if key == "temperature" else key] = a[key]
        modes = (
            a.get("operation_list") if domain == "water_heater" else a.get("hvac_modes")
        )
        attrs["modes"] = tuple(m for m in modes or [] if isinstance(m, str))
        if a.get("temperature_unit"):
            attrs["temperature_unit"] = label(a["temperature_unit"])
        if a.get("operation_mode"):
            attrs["mode"] = label(a["operation_mode"])
    if domain == "sensor":
        unit = label(a.get("unit_of_measurement"))
        if unit:
            attrs["unit"] = unit
        if kind == "power":
            attrs["aggregate"] = "total" in normalize(name).split()
        if kind != "pool" or device_class == "temperature":
            try:
                if not number(float(value)):
                    value = "unknown"
            except ValueError:
                if value not in OFFLINE:
                    value = "unknown"
    if kind == "temperature" and platform == "file":
        # The approved foreground reader checks both freshness and connectivity.
        # File entities can keep reporting the last value indefinitely. History only.
        attrs["history_only"] = True
        if not room:
            label_ = name.removesuffix(" temperature")
            room = (rooms or {}).get(normalize(label_), label_)
    if kind == "camera":
        value = "available" if value not in OFFLINE else value
        names.append(name.removesuffix(" camera"))
    if kind in {"motion", "network"}:
        names.append(name.split(" · ")[0].split(" Motion ")[0].removesuffix(" camera"))
    if kind in {
        "switch",
        "speaker",
        "fan",
        "shade",
        "scene",
        "light",
        "pool",
        "climate",
    }:
        attrs.update(location=original, features=a.get("supported_features"))
    return Point(
        eid,
        kind,
        room,
        name,
        value,
        attrs,
        platform,
        exposed,
        friendly,
        tuple(names),
        identity,
        allowed,
    )


def weather_source(hass, entry, policy):
    """Attribute the registered provider. Never export config entries or coordinates."""
    if entry.platform != "met" or not entry.config_entry_id:
        return {}
    config = hass.config_entries.async_get_entry(entry.config_entry_id)
    if not config or config.domain != "met":
        return {}
    source = {"provider": "Met.no", "source_type": "forecast"}
    if config.data.get("track_home") is not True:
        return source
    source["location_scope"] = "home"
    area = policy.get("weather_area")
    if not isinstance(area, dict):
        return source
    # Optional operator-supplied town label and public centre. Withhold the
    # label if the installation moves or the configured point is uncertain.
    name = area.get("label")
    lat, lon = area.get("latitude"), area.get("longitude")
    home_lat, home_lon = hass.config.latitude, hass.config.longitude
    if (
        isinstance(name, str)
        and re.fullmatch(r"[A-Za-z][A-Za-z ,'-]{1,47}", name)
        and all(number(v) and abs(v) <= 90 for v in (lat, home_lat))
        and all(number(v) and abs(v) <= 180 for v in (lon, home_lon))
    ):
        a = math.sin(math.radians(lat - home_lat) / 2) ** 2
        b = math.sin(math.radians(lon - home_lon) / 2) ** 2
        h = a + math.cos(math.radians(lat)) * math.cos(math.radians(home_lat)) * b
        if h <= math.sin(10 / (2 * 6371)) ** 2:  # within 10 km
            source["area_label"] = name.strip()
    return source


def snapshot(hass, policy, only=None):
    """Build a transient view on the HA event loop. No network request or cached states."""
    from homeassistant.components import scene
    from homeassistant.components.homeassistant import async_should_expose
    from homeassistant.helpers import area_registry as ar
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    areas, devices, registry = (
        ar.async_get(hass),
        dr.async_get(hass),
        er.async_get(hass),
    )
    aliases = {normalize(k): v for k, v in policy.get("room_aliases", {}).items()}
    house = policy.get("house_scope") is True
    result = []
    entries = (
        registry.entities.values()
        if only is None
        else (registry.async_get(eid) for eid in only)
    )
    for entry in entries:
        if not entry:
            continue
        eid = entry.entity_id
        domain = eid.partition(".")[0]
        if entry.disabled_by or domain not in {
            "light",
            "fan",
            "cover",
            "switch",
            "scene",
            "binary_sensor",
            "sensor",
            "media_player",
            "camera",
            "todo",
            "weather",
            "water_heater",
            "climate",
        }:
            continue
        if domain == "switch" and entry.platform not in {"lutron", "intellicenter"}:
            continue
        device = devices.async_get(entry.device_id) if entry.device_id else None
        if device and device.disabled_by:
            continue
        area_id = entry.area_id or (device.area_id if device else None)
        area = areas.async_get_area(area_id) if area_id else None
        room = area.name if area else ""
        if domain == "switch" and entry.platform == "lutron" and not room:
            continue
        current = hass.states.get(eid)
        attrs = current.attributes if current else {}
        dev = (device.name_by_user or device.name) if device else None
        friendly = attrs.get("friendly_name")
        name = entry.name or dev or entry.original_name or friendly
        if domain in {"sensor", "binary_sensor"} and entry.platform != "intellicenter":
            name = friendly or entry.name or entry.original_name or dev
        keypad = None
        if domain == "scene":
            name = entry.name or entry.original_name or friendly
            if entry.platform == "lutron":
                component = hass.data.get(scene.DATA_COMPONENT)
                entity = component.get_entity(eid) if component else None
                room = room or getattr(entity, "_area_name", "")
                keypad = dev
        elif entry.platform == "intellicenter":
            name = entry.name or entry.original_name or friendly
        dc = (
            attrs.get("device_class")
            or entry.device_class
            or entry.original_device_class
        )
        exposed = async_should_expose(hass, "conversation", eid)
        if not house and not exposed:
            continue
        point = as_point(
            eid=eid,
            platform=entry.platform,
            room=room,
            name=name,
            friendly=friendly,
            device_class=dc,
            state=current.state if current else None,
            attributes=attrs,
            aliases=tuple(entry.aliases or ()),
            identity=entry.id,
            exposed=exposed,
            house=house,
            rooms=aliases,
            players=policy.get("players", {}),
            keypad=keypad,
        )
        if point:
            if point.kind == "weather":
                point.attrs.update(weather_source(hass, entry, policy))
            if point.kind == "speaker" and policy.get("playback") is not True:
                point.attrs["local_only"] = True
            if point.kind == "light" and policy.get("lights") is not True:
                continue
            result.append(point)
    return result
