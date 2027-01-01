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
from homeassistant.exceptions import HomeAssistantError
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
from jarvis_input import (
    DOMAIN,
    config_flow,
    home_actions,
    home_assist,
    home_runtime,
    link,
    site_tools,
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
            with patch.object(
                home_assist,
                "room_label",
                side_effect=lambda h, id_: "Study" if id_ == "synthetic" else None,
            ):
                labeled = await assist.timer(
                    dict(action="status", scope="rooms"), lambda: None
                )
            assert labeled["scope"] == "visible_rooms" and labeled["total"] == 1
            assert labeled["timers"][0]["room"] == "Study" and "synthetic" not in str(
                labeled
            )
            assert labeled["running"] == int(action != "pause")
            assert "room" not in result["timers"][0]
            timer = result["timers"][0]
            assert timer["name"] == "Sample"
            assert timer["running"] is (action != "pause")
            assert 0 < timer["seconds_left"] <= 180
    area = area_registry.async_get(hass).async_create("Clock Lab")
    registry = device_registry.async_get(hass)
    fake = SimpleNamespace(area_id=area.id, disabled_by=None)
    with patch.object(type(registry), "async_get", return_value=fake):
        assert home_assist.room_label(hass, "fixture") == "Clock Lab"
        fake.disabled_by = True
        assert not home_assist.room_label(hass, "fixture")
    assert not home_assist.room_label(hass, "missing")
    print("Read-only timer room labels and paused counts passed")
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


async def verify_continuation(hass):
    """Exercise the real STT adapter without any microphone, socket or HA action."""
    ns = SimpleNamespace
    cfg = dict(
        pipeline_id="demo", device_id="fixture", satellite_id="assist_satellite.demo"
    )
    policy = dict(room="Study", followups=True, rolling_followups=True)
    jobs = []

    def schedule(core, coro, label):
        jobs.append(asyncio.create_task(coro))

    entry = ns(data=cfg, entry_id="synthetic", async_create_background_task=schedule)
    entity = stt.PairedInput(entry, (policy, True))
    entity.hass = hass
    entity.entity_id = "stt.paired_demo"
    run = ns(
        id="run",
        device_id=cfg["device_id"],
        satellite_id=cfg["satellite_id"],
        start_stage="stt",
        end_stage="tts",
        pipeline=ns(
            stt_engine=entity.entity_id,
            tts_engine="tts.jarvis_voice",
            conversation_engine="conversation.jarvis_realtime",
            prefer_local_intents=False,
        ),
    )
    debug = ns(events=[])
    runtime = ns(
        device_audio_queues={},
        pipeline_debug={"demo": {"run": debug}},
        pipeline_runs=ns(_pipeline_runs={"demo": {"run": run}}),
    )
    sent = []
    arms = []
    ref = "turn" + "1" * 32

    class Peer:
        async def open(self, config, tls):
            assert config == cfg and tls

        async def write(self, event):
            if event.type == "transcribe":
                ctx = stt.Transcribe.from_event(event).context
                assert ctx["rolling_followups"] and ctx["can_listen"]
                sent.append(ctx["depth"])

        async def read(self):
            return stt.Transcript(
                ref, context={"listen_again": False, "rolling_followups": True}
            ).event()

        async def serve(self, token, dispatch, arm):
            assert token == ref
            arms.append(arm)

        def close(self):
            pass

    async def capture(voice=True, late_start=None):
        count = 0
        debug.events.clear()

        async def frames():
            nonlocal count
            for _ in range(250):
                frame = bytes(640)
                count += 1
                if voice and count == 3:
                    if late_start:
                        late_start()
                    debug.events.append(ns(type="stt-vad-start"))
                runtime.device_audio_queues["fixture"].queue.put_nowait(frame)
                yield frame
                if voice and count == 12:
                    break

        result = await entity.async_process_audio_stream(None, frames())
        await asyncio.gather(*jobs)
        jobs.clear()
        assert result.result == stt.stt.SpeechResultState.SUCCESS
        assert not runtime.device_audio_queues
        assert result.text == (ref if voice and not late_start else "")
        assert entity.conversations["fixture"].pending is None
        return count

    with (
        patch.dict(hass.data, {stt.KEY_ASSIST_PIPELINE: runtime}),
        patch.object(entity, "_check_site", return_value=None),
        patch.object(stt, "Channel", Peer),
    ):
        for _ in range(5):
            await capture()
            assert arms[-1]() is True
        assert sent == [0, 1, 2, 2, 2]
        # Four seconds of 16 kHz mono, 16 bit audio. No outbound turn.
        assert await capture(False) == 200
        assert len(sent) == 5
        eid = "media_player.study"
        policy.update(
            playback=True,
            players={eid: "Study"},
            stations={"Mix": "https://radio.example.org/mix"},
            fallback="Mix",
            sonos_radio_stations=["Mix"],
        )
        policy["stations"] = link.station_targets(policy)
        player = ns(
            state="idle",
            attributes={
                "group_members": [eid],
                "is_volume_muted": False,
                "volume_level": 0.15,
            },
        )
        rejected = HomeAssistantError(
            translation_domain="sonos",
            translation_key="upnp_call_failed",
            translation_placeholders={"error_code": "714"},
        )

        def start_music():
            player.state = "playing"
            hass.states.async_set(eid, player.state, player.attributes)

        async def play(*args, **kwargs):
            # A radio stream may report paused for longer than a second.
            player.state = "paused"
            hass.states.async_set(eid, player.state, player.attributes)
            asyncio.get_running_loop().call_later(2.4, start_music)

        hass.states.async_set(eid, player.state, player.attributes)
        with (
            patch.object(
                site_tools, "get_players", return_value={eid: ("Study", player)}
            ),
            patch.object(
                type(hass.services), "async_call", AsyncMock(side_effect=rejected)
            ) as service,
        ):
            await capture()
            assert sent[-1] == 0 and not arms[-2]()
            result = await entity.conversations["fixture"].current.call(
                "music", {"action": "play"}
            )
            assert result == {
                "status": "failed",
                "room": "Study",
                "reason": "unsupported_format",
            }
            service.assert_awaited_once_with(
                "media_player",
                "play_media",
                {
                    "entity_id": eid,
                    "media_content_type": "music",
                    "media_content_id": "x-rincon-mp3radio://radio.example.org/mix",
                },
                blocking=True,
            )
            assert arms[-1]()
            await capture()
            assert sent[-1] == 1
            result = await entity.conversations["fixture"].current.call(
                "music", {"action": "play"}
            )
            assert result["status"] == "failed" and arms[-1]()
            count = len(sent)
            await capture(late_start=start_music)
            assert len(sent) == count
            player.state = "idle"
            hass.states.async_set(eid, player.state, player.attributes)
            service.side_effect = play
            await capture()
            result = await entity.conversations["fixture"].current.call(
                "music", {"action": "play"}
            )
            assert result["status"] == "ok" and service.await_count == 3
            assert not arms[-1]() and entity.conversations["fixture"].pending is None
            print("Sonos radio, rejected-play follow-up, late start and success passed")
    print(
        "Rolling STT, four seconds of local silence, new wake and music suppression passed"
    )


async def verify_overlap(hass):
    """Overlap actual HA capture callbacks on synthetic independent STT runs."""
    from homeassistant.components.assist_pipeline.run import PipelineRun

    ns = SimpleNamespace
    rooms = {"first": "Study", "second": "Den"}
    jobs = []
    seen = []
    bound = {}
    cfg = {
        "pipeline_id": "demo",
        "device_id": "first",
        "satellite_id": "assist_satellite.first",
    }
    policy = {
        **cfg,
        "follow_device_area": True,
        "assigned_voice_pe": True,
        "room": "Study",
        "rolling_followups": True,
        "followups": True,
    }

    def schedule(core, coro, label):
        jobs.append(asyncio.create_task(coro))

    entry = ns(data=cfg, entry_id="demo", async_create_background_task=schedule)
    entity = stt.PairedInput(entry, (policy, True))
    entity.hass = hass
    entity.entity_id = "stt.demo"
    entity.house = home_runtime.House(hass, policy, lambda: None)
    pipeline = ns(
        stt_engine=entity.entity_id,
        tts_engine="tts.jarvis_voice",
        conversation_engine="conversation.jarvis_realtime",
        prefer_local_intents=False,
    )
    runs = {
        d: ns(
            id=d,
            device_id=d,
            _device_id=d,
            satellite_id="assist_satellite." + d,
            hass=hass,
            context=Context(),
            debug_recording_queue=None,
            start_stage="stt",
            end_stage="tts",
            pipeline=pipeline,
        )
        for d in rooms
    }
    runtime = ns(
        device_audio_queues={},
        pipeline_runs=ns(_pipeline_runs={"demo": runs}),
        pipeline_debug={
            "demo": {d: ns(events=[ns(type="stt-vad-start")]) for d in rooms}
        },
    )

    def source(h, run, config, pol):
        return run.device_id, run.satellite_id, rooms[run.device_id]

    class Peer:
        async def open(self, config, tls):
            self.device = config["device_id"]
            self.frames = []

        async def write(self, event):
            if event.type == "transcribe":
                ctx = stt.Transcribe.from_event(event).context
                assert ctx["voice_area"] == rooms[self.device]
                seen.append((self.device, ctx["depth"]))
            if event.type == "audio-chunk":
                self.frames.append(stt.AudioChunk.from_event(event).audio)

        async def read(self):
            assert self.frames == [self.device.encode()[:1] * 640] * 12
            return stt.Transcript(
                "turn" + self.device[0] * 32
                if self.device == "first"
                else "turn" + "a" * 32,
                context={"rolling_followups": True},
            ).event()

        async def serve(self, ref, dispatch, arm):
            bound[self.device] = dispatch, arm

        def close(self):
            pass

    async def speak(d, barrier):
        async def frames():
            for _ in range(12):
                if barrier:
                    await barrier.wait()
                frame = d.encode()[:1] * 640
                PipelineRun.capture_audio(runs[d], frame)
                yield frame

        result = await entity.async_process_audio_stream(None, frames())
        assert result.result == stt.stt.SpeechResultState.SUCCESS

    with (
        patch.dict(hass.data, {stt.KEY_ASSIST_PIPELINE: runtime}),
        patch.object(entity, "_check_site", return_value=None),
        patch.object(stt.voice_area, "source", source),
        patch.object(stt, "Channel", Peer),
    ):
        barrier = asyncio.Barrier(2)
        await asyncio.gather(*(speak(d, barrier) for d in rooms))
        await asyncio.gather(*jobs)
        assert sorted(seen) == [("first", 0), ("second", 0)]
        assert not runtime.device_audio_queues
        old = bound.copy()
        assert all(arm() for _, arm in old.values())
        await speak("second", None)
        await asyncio.gather(*jobs)
        assert seen[-1] == ("second", 1)
        assert old["first"][1]() and not old["second"][1]()
        assert await old["second"][0]("home_status", {}) == {"status": "expired"}
        assert not runtime.device_audio_queues
    print(
        "Overlapping HA capture, independent follow-ups and stale tool rejection passed"
    )


async def verify_combined(hass, house, assist):
    """Real Core state and Assist resolution with fictional endpoints and no network."""
    from jarvis_input import television as tv_module

    for name in ("light.desk", "light.pendant"):
        hass.states.async_set(name, "off", hass.states.get(name).attributes)
    player, remote = "media_player.unit", "remote.unit"
    hass.states.async_set(player, "paused", {"app_name": "Fictional"})
    hass.states.async_set(remote, "on", {})
    hass.services.async_register("media_player", "media_play", AsyncMock())
    policy = dict(
        house.policy,
        follow_device_area=True,
        satellite_id="assist_satellite.check",
        apple_tvs={"Study": "sample-device"},
    )
    view = house.for_origin(policy, lambda: None)
    turn = home_runtime.HouseholdTurn(
        view, SimpleNamespace(suppress_listening=False), Context(), lambda: None
    )
    turn.origin = (policy["device_id"], policy["satellite_id"], "Study")
    turn.assist = assist
    seen = []

    async def simulate(domain, svc, params, *args, **kwargs):
        entities = params["entity_id"]
        for entity_id in [entities] if isinstance(entities, str) else entities:
            seen.append((domain, svc, entity_id))
            current = hass.states.get(entity_id)
            hass.states.async_set(
                entity_id,
                "playing" if domain == "media_player" else "on",
                dict(current.attributes),
            )

    with (
        patch.object(tv_module, "entities", return_value=(player, remote)),
        patch.object(
            type(hass.services), "async_call", AsyncMock(side_effect=simulate)
        ),
    ):
        result = await turn.call(
            "combined_control",
            {
                "home_control": {
                    "steps": [{"kind": "light", "action": "on", "room": "Study"}]
                },
                "television": {"action": "resume", "room": "here"},
            },
        )
        assert result["status"] == "ok", result
        assert result["home_control"]["confirmed"] == 2
        assert result["television"]["status"] == "ok" and turn.suppress_listening
        # Core may resolve HassTurnOn via the generic domain or the light domain.
        assert all(d in {"homeassistant", "light", "media_player"} for d, _, _ in seen)
        assert sorted(
            ("light" if d == "homeassistant" else d, s, e) for d, s, e in seen
        ) == [
            ("light", "turn_on", "light.desk"),
            ("light", "turn_on", "light.pendant"),
            ("media_player", "media_play", player),
        ], seen
        assert not view.busy and not view.review.pending
        assert (await turn.call("television", {"action": "pause"}))[
            "status"
        ] == "blocked"
    print(
        "Combined Core lighting and playback with verified state and one-use guard passed"
    )


async def verify_lighting_store(hass, folder):
    from homeassistant.helpers.storage import Store
    from jarvis_input import light_memory
    from jarvis_input.home_model import Point

    sid = "jarvis_input.lights.synthetic"

    def make_book():
        return light_memory.Book(Store(hass, 1, sid, private=True, atomic_writes=True))

    cfg = dict(
        room="Study",
        device_id="synthetic",
        satellite_id="test-voice",
        lights=True,
        follow_device_area=True,
        native_assist=True,
    )
    house = home_runtime.House(hass, cfg, lambda: None)
    house.lighting = make_book()
    p = Point(
        "light.synthetic",
        "light",
        "Study",
        "Fixture",
        "on",
        {"level": 30, "dimmable": True},
        "lutron",
        False,
        identity="synthetic-identity",
    )
    house.points = lambda only=None: [p]
    turn = SimpleNamespace(
        house=house, origin=("synthetic", "test-voice", "Study"), check=lambda: None
    )
    result = await light_memory.handle(turn, dict(action="save", name="reading"))
    assert result["saved"]
    f = Path(folder) / ".storage" / sid
    assert (
        f.resolve() == Path(folder).resolve() / ".storage" / sid
        and f.is_file()
        and not f.stat().st_mode & 0o077
    )
    assert p.eid not in f.read_text() and p.identity not in f.read_text()
    house.lighting = make_book()
    assert (await light_memory.handle(turn, dict(action="list")))["names"] == [
        "reading"
    ]
    assert (await light_memory.handle(turn, dict(action="preview", name="reading")))[
        "changes"
    ] == 0
    await light_memory.handle(turn, dict(action="forget", name="reading"))
    assert not (await make_book().read(turn))
    from jarvis_input import exit_path

    path_key = "jarvis_input.paths.synthetic"

    def paths():
        return exit_path.Paths(
            Store(hass, 1, path_key, private=True, atomic_writes=True)
        )

    house.paths = paths()
    held = (("fixture",), object(), object(), 3)
    with (
        patch.dict(house.policy, playback=True),
        patch.object(exit_path.viewing, "resources", return_value=held),
    ):
        assert (await exit_path.handle(turn, dict(action="teach")))["preview"]
        assert (await exit_path.handle(turn, dict(action="save")))["saved"]
        house.paths = paths()
        assert (await exit_path.handle(turn, dict(action="preview")))["levels"] == [30]
        f = Path(folder) / ".storage" / path_key
        assert f.is_file() and not f.stat().st_mode & 0o077
        assert p.eid not in f.read_text() and p.identity not in f.read_text()
        assert (await exit_path.handle(turn, dict(action="forget")))["forgotten"]
        assert not (await paths().read(turn))
    print("Private path preview, save, reload and forget passed")
    # Confirm the installed transition schema and both routes using an empty
    # Core instance and mock services. No existing light registry is involved.
    from dataclasses import replace
    from homeassistant.components import light as lamp
    from homeassistant.components.light import LightEntityFeature
    from jarvis_input.home_graph import as_point
    import voluptuous as vol

    request_schema = vol.Schema(lamp.LIGHT_TURN_OFF_SCHEMA)
    cfg["house_scope"] = True
    turn.assist = home_assist.Assist(hass, Context(), "synthetic")
    origin = as_point(
        eid="light.native",
        platform="lutron",
        room="Study",
        name="Local",
        friendly="Study Local",
        device_class=None,
        state="on",
        attributes={
            "supported_color_modes": ["brightness"],
            "supported_features": LightEntityFeature.TRANSITION,
            "brightness": 120,
        },
        identity="origin",
        house=True,
    )
    protected = replace(
        origin, eid="light.protected", room="Gallery", identity="protected"
    )
    roster = [origin, protected]
    house.points = lambda only=None: [
        p for p in roster if only is None or p.eid in only
    ]
    calls = []

    async def simulated(domain, service, data, **kw):
        assert (domain, service) == ("light", "turn_off")
        assert data["entity_id"] == [origin.eid] and origin.eid in house.busy
        calls.append(data)
        if "transition" in data:
            assert (
                request_schema({"transition": data["transition"]})["transition"] == 600
            )
        else:
            roster[0] = replace(origin, state="off")

    with (
        patch.object(type(hass.services), "has_service", return_value=True),
        patch.object(type(hass.services), "async_call", side_effect=simulated),
    ):
        proof = await light_memory.handle(turn, dict(action="fade_out", seconds=600))
        assert proof["status"] == "sent" and proof["completion_verified"] is False
        assert len(calls) == 1 and "transition" in calls[0]
        proof = await light_memory.handle(
            turn, dict(action="off_except", rooms=["gallery"])
        )
        assert proof["status"] == "approval_required" and len(calls) == 1
        reviewed = await house.decide(house.review.get()[0], True, Context())
        assert reviewed["status"] == "ok" and len(calls) == 2 and roster[1] == protected
    print("Core native 600 second fade and approved room exclusion passed")
    print("Private lighting store, reload, level preview and forget passed")


async def verify_movie_store(hass, folder):
    from homeassistant.helpers.storage import Store
    from jarvis_input import movie_levels
    from unittest.mock import patch

    item = "jarvis_input.movie_levels.synthetic"

    def book():
        return movie_levels.Preferences(
            Store(hass, 1, item, private=True, atomic_writes=True)
        )

    origin = ("example", "speaker", "Cinema")
    cfg = dict(
        device_id=origin[0],
        satellite_id=origin[1],
        room=origin[2],
        playback=True,
        lights=True,
        follow_device_area=True,
        native_assist=True,
    )
    house = home_runtime.House(hass, cfg, lambda: None)
    turn = SimpleNamespace(house=house, origin=origin, check=lambda: None)
    route = SimpleNamespace(
        room=origin[2],
        movie=62,
        ceiling=65,
        device="synthetic-device",
        mac="synthetic-receiver",
    )
    ids = ("media_player.trial", "remote.trial")
    held = (ids, None, route, 3)
    hass.states.async_set(ids[0], "idle", dict(source_list=["Netflix"]))
    house.movie_levels = book()
    with patch.object(movie_levels.viewing, "resources", return_value=held):
        saved = await movie_levels.handle(
            turn, dict(action="save", app="Netflix", level=54)
        )
        assert saved["saved"]
        f = Path(folder) / ".storage" / item
        assert f.is_file() and not f.stat().st_mode & 0o077
        assert not any(
            t in f.read_text() for t in ("Netflix", route.device, route.mac, ids[0])
        )
        house.movie_levels = book()
        with house.reserve(ids):
            assert await movie_levels.target(turn, held, dict(app="Netflix")) == 54
            assert (
                await movie_levels.target(turn, held, dict(app="Netflix", volume=57))
                == 57
            )
        assert (await movie_levels.handle(turn, dict(action="forget", app="Netflix")))[
            "forgotten"
        ]
        assert not await book().load()
    hass.states.async_remove(ids[0])
    print("Private movie levels, storage reload, temporary override and forget passed")


async def verify_music_start(hass):
    from jarvis_input.home_model import Point

    eid = "media_player.synthetic_speaker"
    light = "light.music_test"
    attrs = {
        "group_members": [eid],
        "queue_size": 1,
        "volume_level": 0.12,
        "is_volume_muted": False,
    }

    def check():
        pass

    def speaker():
        return hass.states.get(eid)

    def players(*a):
        return {eid: ("Study", speaker())}

    def points(only=None):
        result = [
            Point(
                eid,
                "speaker",
                "Study",
                "Speaker",
                speaker().state,
                dict(
                    volume=round(100 * speaker().attributes["volume_level"]),
                    grouped=False,
                ),
                "sonos",
                False,
                identity="fictional-a",
            ),
            Point(
                light,
                "light",
                "Study",
                "Desk",
                "on",
                dict(dimmable=True, level=hass.states.get(light).attributes["level"]),
                "lutron",
                False,
                identity="fictional-b",
            ),
        ]
        return [p for p in result if only is None or p.eid in only]

    cfg = dict(
        room="Study",
        device_id="synthetic",
        satellite_id="voice",
        native_assist=True,
        playback=True,
        follow_device_area=True,
        lights=True,
        players={eid: "Study"},
    )
    h = home_runtime.House(hass, cfg, check)
    h.points = points
    hass.states.async_set(eid, "paused", attrs)
    hass.states.async_set(light, "on", dict(level=39))
    seen = []

    async def fake(domain, service, params, *a, **kw):
        seen.append(service)
        if service == "volume_set":
            assert params["entity_id"] == [eid] and eid in h.busy
            attrs["volume_level"] = params["volume_level"]
            hass.states.async_set(eid, "paused", attrs.copy())
        elif service == "media_play":
            assert params["entity_id"] == eid and eid in h.busy
            hass.states.async_set(eid, "playing", attrs.copy())
        else:
            assert (
                service == "turn_on"
                and params["entity_id"] == [light]
                and light in h.busy
            )
            hass.states.async_set(light, "on", dict(level=params["brightness_pct"]))

    with (
        patch.object(site_tools, "get_players", side_effect=players),
        patch.object(type(hass.services), "has_service", return_value=True),
        patch.object(type(hass.services), "async_call", AsyncMock(side_effect=fake)),
    ):
        turn = home_runtime.HouseholdTurn(
            h, site_tools.tool_set(hass, cfg, check, h.reserve), Context(), check
        )
        turn.origin = ("synthetic", "voice", "Study")
        result = await turn.call("music", dict(action="play", dim=True, volume=18))
        assert result.get("status") == "ok" and seen == [
            "volume_set",
            "media_play",
            "turn_on",
        ], (result, seen)
        assert turn.suppress_listening and not h.busy
        assert hass.states.get(light).attributes["level"] == 34
        assert speaker().attributes["volume_level"] == 0.18
    hass.states.async_remove(eid)
    hass.states.async_remove(light)
    print("Core music volume, queue and dimming readback passed")


async def run(folder):
    assert stt.PairedInput.supported_languages == ["en"]
    hass = await empty_home(folder)
    await verify_music_start(hass)
    await verify_movie_store(hass, folder)
    await verify_lighting_store(hass, folder)
    await verify_continuation(hass)
    await verify_overlap(hass)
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
    await verify_combined(hass, house, assist)
    registry = area_registry.async_get(hass)
    for name in (
        "West Bedroom",
        "West Bathroom",
        "Guest West Bathroom",
        "West Hallway",
    ):
        registry.async_create(name)
    assert stt.voice_area.suite_rooms(hass, "West Bedroom", {}) == [
        "West Bathroom",
        "West Hallway",
    ]


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without optimization to enable assertions.")
    with tempfile.TemporaryDirectory() as folder:
        asyncio.run(asyncio.wait_for(run(folder), timeout=15))
