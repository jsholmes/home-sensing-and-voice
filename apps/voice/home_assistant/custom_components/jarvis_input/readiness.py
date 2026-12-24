"""Optional, local-only commissioning evidence. No labels, states, or credentials."""

import asyncio
import json
import logging
import os
import tempfile
import time
from collections import Counter
from pathlib import Path

from . import MIC_KEY
from .home_assist import TIMERS, Assist
from .home_model import inspect_house, normalize
from .home_runtime import recent

_LOGGER = logging.getLogger(__name__)


def _save(folder, info):
    with tempfile.NamedTemporaryFile(mode="w", dir=folder, delete=False) as f:
        json.dump(info, f, sort_keys=True)
    os.replace(f.name, folder / "readiness.json")


async def report(house):
    if house.policy.get("readiness") is not True:
        return
    from homeassistant.core import Context
    from homeassistant.util import dt as dt_util

    info = {"version": "0.3.0", "at": dt_util.utcnow().isoformat()}
    if station := house.hass.data.get("jarvis_intercom.local"):
        # Exercise the actual room selector at startup without placing a call.
        rooms = station.hub.handle("self-check", {"op": "rooms"})["rooms"]
        info["intercom"] = {
            "enabled": len(rooms),
            "ready": sum(r["state"] == "ready" for r in rooms),
            "native_phone": MIC_KEY in house.hass.data,
        }
    try:
        house.verify()
        started = time.monotonic()
        points = house.points()
        info["inventory_ms"] = round((time.monotonic() - started) * 1000, 1)
        info["counts"] = dict(Counter(p.kind for p in points))
        info["rooms"] = len({normalize(p.room) for p in points if p.room})
        info["dimmable"] = sum(bool(p.attrs.get("dimmable")) for p in points)
        info["located_scenes"] = sum(p.kind == "scene" and bool(p.room) for p in points)
        info["assist_visible"] = sum(p.exposed for p in points)
        info["overview"] = inspect_house(
            points, {"topic": "overview"}, house.here, house.aliases
        )["status"]
        info["list_visible"] = any(p.exposed and p.kind == "shopping" for p in points)
        try:
            async with asyncio.timeout(3):
                for topic in ["occupancy", "idle_lights"]:
                    info[topic + "_history"] = (
                        await recent(
                            house.hass,
                            points,
                            {"topic": topic, "minutes": 20},
                            house.here,
                            house.aliases,
                        )
                    )["status"]
        except Exception as exc:
            info["history_error"] = type(exc).__name__
        assist = Assist(house.hass, Context(), house.policy["device_id"])
        await assist.get()
        keys = [
            "HassTurnOn",
            "HassLightSet",
            "HassSetPosition",
            "HassFanSetSpeed",
            "HassSetVolume",
            "HassListAddItem",
            "HassListCompleteItem",
            "todo__get_items",
            *TIMERS.values(),
        ]
        info["assist"] = [k for k in keys if assist.tool(k)]
        here = house.here
        for kind, action in (("light", "on"), ("fan", "off"), ("speaker", "mute")):
            try:
                steps = house.prepare([{"kind": kind, "room": here, "action": action}])
                cmds = house.compile(steps)
                info[kind + "_route"] = (
                    "assist"
                    if all(assist.resolve(c) is not None for c in cmds)
                    else "pinned"
                )
            except Exception as exc:
                info[kind + "_route"] = type(exc).__name__
        info["ready"] = True
    except Exception as exc:
        info["error"] = type(exc).__name__
        _LOGGER.warning("Household checks incomplete (%s)", type(exc).__name__)
    await house.hass.async_add_executor_job(
        _save, Path(house.hass.config.path(".jarvis_paired")), info
    )
