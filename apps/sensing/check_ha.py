"""Optional real Home Assistant template smoke test with in-memory states only."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

from homeassistant.core import HomeAssistant
from homeassistant.helpers.template import Template
from homeassistant.util import dt


async def check() -> None:
    with TemporaryDirectory() as config:
        hass = HomeAssistant(config)
        template = Template(Path(__file__).with_name("zones.jinja").read_text(), hass)
        now = int(dt.utcnow().timestamp())
        hass.states.async_set("binary_sensor.demo_motion", "on", {"sampled_at": now})
        for age, expected in [(0, "person_seen"), (180, "unknown")]:
            record = {
                "state": "person_seen",
                "at": now - age,
                "acquired_at": now - age,
                "stats_at": now - age,
            }
            hass.states.async_set(
                "sensor.demo_camera_bridge", "ok", {"cameras": {"approach": record}}
            )
            rows = template.async_render()
            states = [row["state"] for row in rows]
            if states != ["active", "unknown", expected]:
                raise AssertionError(states)
        print("Home Assistant rendered fresh and cached synthetic states correctly.")


if __name__ == "__main__":
    asyncio.run(check())
