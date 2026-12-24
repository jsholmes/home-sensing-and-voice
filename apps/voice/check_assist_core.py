"""Standalone compatibility check inside a Core Python environment.

Run as its own process. No existing configuration, HTTP server, provider, microphone
or live devices. This is deliberately separate from the standard offline suite.
"""

import asyncio
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

from homeassistant import loader
from homeassistant.components import intent as intent_component
from homeassistant.components import llm as llm_component
from homeassistant.components.cover import intent as cover_intent
from homeassistant.components.fan import intent as fan_intent
from homeassistant.components.fan import llm as fan_tools
from homeassistant.components.homeassistant import exposed_entities
from homeassistant.components.http import current_request
from homeassistant.components.intent import llm as intent_tools
from homeassistant.components.intent import timers
from homeassistant.components.light import intent as light_intent
from homeassistant.components.light import llm as light_tools
from homeassistant.components.media_player import intent as media_intent
from homeassistant.components.media_player import llm as media_tools
from homeassistant.components.todo import intent as todo_intent
from homeassistant.components.todo import llm as todo_tools
from homeassistant.config_entries import ConfigEntries
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import (
    area_registry,
    device_registry,
    entity_registry,
    floor_registry,
    integration_platform,
    label_registry,
    llm,
)

sys.path.insert(
    0, str(Path(__file__).resolve().parent / "home_assistant" / "custom_components")
)
from jarvis_input import (  # noqa: E402
    DOMAIN,
    config_flow,
    home_actions,
    home_assist,
    home_runtime,
    stt,
)


async def empty_home(folder):
    hass = HomeAssistant(folder)
    hass.config.skip_pip = True
    hass.config_entries = ConfigEntries(hass, {})
    # Mark this process's empty registry ready without bootstrapping Core.
    hass.config_entries._initialized.set()
    loader.async_setup(hass)
    device_registry.async_setup(hass)
    for registry in (
        floor_registry,
        label_registry,
        area_registry,
        device_registry,
        entity_registry,
    ):
        await registry.async_load(hass, load_empty=True)
    area = area_registry.async_get(hass).async_create("Study")
    entities = entity_registry.async_get(hass)
    samples = [
        ("light", "lutron", "Desk", "off", {"supported_color_modes": ["brightness"]}),
        (
            "light",
            "lutron",
            "Pendant",
            "off",
            {"supported_color_modes": ["brightness"]},
        ),
        (
            "cover",
            "lutron",
            "Blind",
            "open",
            {"device_class": "shade", "supported_features": 15},
        ),
        (
            "cover",
            "intellicenter",
            "Water",
            "closed",
            {"device_class": "shade", "supported_features": 15},
        ),
        ("fan", "lutron", "Vent", "off", {"supported_features": 57}),
        (
            "media_player",
            "sonos",
            "Audio",
            "idle",
            {
                "supported_features": 16777215,
                "volume_level": 0.3,
                "is_volume_muted": False,
            },
        ),
        ("todo", "shopping_list", "Shopping List", "0", {"supported_features": 7}),
    ]
    for domain, platform, label, state, attrs in samples:
        entry = entities.async_get_or_create(
            domain,
            platform,
            label,
            suggested_object_id=label.lower(),
            original_name=label,
        )
        entities.async_update_entity(entry.entity_id, area_id=area.id)
        hass.states.async_set(entry.entity_id, state, {"friendly_name": label, **attrs})
    exposure = MagicMock()
    exposure.async_should_expose.return_value = True
    hass.data[exposed_entities.DATA_EXPOSED_ENTITIES] = exposure
    hass.http = MagicMock()
    with patch.object(
        integration_platform, "async_process_integration_platforms", AsyncMock()
    ):
        await intent_component.async_setup(hass, {})
    for module in (light_intent, fan_intent, media_intent, todo_intent, cover_intent):
        await module.async_setup_intents(hass)
    hass.services.async_register("light", "turn_on", AsyncMock())
    return hass


def fixture_api(hass):
    assist = home_assist.Assist(hass, Context(), "synthetic")
    with patch.object(intent_tools, "async_device_supports_timers", return_value=True):
        tools = []
        for component in (
            intent_tools,
            light_tools,
            fan_tools,
            media_tools,
            todo_tools,
        ):
            available = component.async_get_tools(
                hass, assist.context, llm.LLM_API_ASSIST
            )
            if available:
                tools.extend(available.tools)
    for tool in tools:
        tool.integration = "fixture"
    assist.api = llm.APIInstance(
        api=llm_component.AssistAPI(hass),
        api_prompt="",
        llm_context=assist.context,
        tools=tools,
    )
    return assist


async def verify_targets(hass, house, assist):
    cases = [
        ("fan", "set", 50, None, {"fan.vent"}),
        ("speaker", "volume", 21, None, {"media_player.audio"}),
        ("speaker", "mute", None, None, {"media_player.audio"}),
        ("shade", "close", None, None, {"cover.blind"}),
        ("shade", "set", 20, None, {"cover.blind"}),
        ("light", "on", None, None, {"light.desk", "light.pendant"}),
        ("light", "set", 37, "Desk", {"light.desk"}),
    ]
    for kind, action, value, name, expected in cases:
        request = dict(kind=kind, action=action, room="here")
        if value is not None:
            request["value"] = value
        if name is not None:
            request["name"] = name
        (step,) = house.prepare([request])
        (cmd,) = home_actions.compile_step(step)
        slots = assist.resolve(cmd)
        assert slots is not None, (kind, action)
        with patch.object(type(hass.services), "async_call", AsyncMock()) as calls:
            await assist.invoke(cmd.intent, slots)
            assert calls.await_count == len(expected)
            assert {c.args[2]["entity_id"] for c in calls.await_args_list} == expected
            if action == "volume":
                assert calls.await_args.args[2]["volume_level"] == 0.21
            if action == "set" and kind == "light":
                assert calls.await_args.args[2]["brightness_pct"] == 37
    print("Core target matching and converted values passed")


async def verify_lists(hass, house, assist):
    items = {"todo.shopping_list": {"items": [{"summary": "Sample", "uid": "redact"}]}}
    with patch.object(type(hass.services), "async_call", AsyncMock(return_value=items)):
        result = await assist.shopping({"action": "list"}, house.points(), lambda: None)
        assert result == {"status": "ok", "total": 1, "items": ["Sample"]}
    with patch.object(timers.TimerManager, "is_timer_device", return_value=True):
        for action in ("start", "pause", "resume", "cancel"):
            args = {"action": action, "name": "Sample"}
            if action == "start":
                args["seconds"] = 180
            await assist.timer(args, lambda: None)
            if action == "cancel":
                break
            result = await assist.timer({"action": "status"}, lambda: None)
            timer = result["timers"][0]
            assert timer["name"] == "Sample"
            assert timer["running"] is (action != "pause")
            assert 0 < timer["seconds_left"] <= 180
    print("Synthetic list and timer lifecycle passed")


async def verify_review(hass, house, assist):
    hass.data[DOMAIN] = {"fixture": house}
    result = await house.control(
        {"steps": [{"kind": "light", "action": "on", "room": "all"}]},
        assist,
        lambda: None,
    )
    assert result["status"] == "approval_required"

    def user(uid, admin):
        return {"hass_user": SimpleNamespace(id=uid, is_admin=admin)}

    token = current_request.set(user("visitor", False))
    try:
        with patch.object(
            config_flow.ReviewFlow,
            "config_entry",
            new_callable=PropertyMock,
            return_value=SimpleNamespace(entry_id="fixture"),
        ):
            flow = config_flow.ReviewFlow()
            flow.hass = hass
            flow.context = {}
            flow.handler = flow.flow_id = "fixture"
            assert (await flow.async_step_init())["reason"] == "admin_required"
            current_request.set(user("operator", True))
            proposal = await flow.async_step_init()
            assert "Desk" in proposal["description_placeholders"]["summary"]
            current_request.set(user("different", True))
            assert (await flow.async_step_init({"approve": True}))[
                "reason"
            ] == "changed"
            current_request.set(user("operator", True))

            async def fake(domain, service, data, **kwargs):
                assert (domain, service) == ("light", "turn_on")
                assert set(data["entity_id"]) == {"light.desk", "light.pendant"}
                assert kwargs["context"].user_id == "operator"
                for eid in data["entity_id"]:
                    hass.states.async_set(eid, "on", hass.states.get(eid).attributes)

            with patch.object(
                type(hass.services), "async_call", AsyncMock(side_effect=fake)
            ) as calls:
                assert (await flow.async_step_init({"approve": True}))["reason"] == "ok"
                assert (await flow.async_step_init({"approve": True}))[
                    "reason"
                ] == "no_request"
                calls.assert_awaited_once()
    finally:
        current_request.reset(token)
    print("Admin review, readback and replay checks passed")


async def run(folder):
    assert stt.PairedInput.supported_languages == ["en"]
    hass = await empty_home(folder)
    house = home_runtime.House(
        hass,
        {
            "room": "Study",
            "device_id": "synthetic",
            "lights": True,
            "playback": True,
            "players": {"media_player.audio": "Study"},
        },
        lambda: None,
    )
    assist = fixture_api(hass)
    await verify_targets(hass, house, assist)
    await verify_lists(hass, house, assist)
    await verify_review(hass, house, assist)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without optimization to enable assertions.")
    with tempfile.TemporaryDirectory() as folder:
        asyncio.run(asyncio.wait_for(run(folder), timeout=15))
