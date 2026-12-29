"""Run separately inside Core with an empty registry, simulated speaker and tone."""

import asyncio
import base64
import tempfile
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from aiohttp import ClientSession
from homeassistant.components.assist_satellite.entity import AssistSatelliteEntity

from check_assist_core import empty_home, stt

# isort: split
# The Core harness adds the isolated component directory to sys.path.
from jarvis_input import camera
from jarvis_input import intercom_ha as ic

VOICE = bytes([13, 0, 243, 255]) * 4000


async def signaling():
    endpoint = camera.PhoneInput(NS(entry_id="demo"))
    endpoint.entity_id = "camera.test_audio"
    offer = "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\na=sendonly\r\n"
    answer = offer.replace("sendonly", "recvonly")
    mailbox = []
    await endpoint.async_handle_async_webrtc_offer(offer, "unsolicited", mailbox.append)
    assert mailbox.pop().as_dict()["type"] == "error"
    ticket = endpoint.signal("demo", {"op": "mic_open"})["ticket"]
    await endpoint.async_handle_async_webrtc_offer(
        offer + "m=video 9 RTP/AVP 96\r\n", "v", mailbox.append
    )
    assert mailbox.pop().as_dict()["type"] == "error"
    await endpoint.async_handle_async_webrtc_offer(offer, "first", mailbox.append)
    item = camera.RTCIceCandidateInit(
        "candidate:1 1 udp 2122260223 192.0.2.3 1025 typ host",
        sdp_mid="0",
        sdp_m_line_index=0,
    )
    await endpoint.async_on_webrtc_candidate("other", item)
    await endpoint.async_on_webrtc_candidate("first", item)
    payload = {"op": "mic_signal", "ticket": ticket}
    for actor, proof in [("demo", "invalid"), ("other", ticket)]:
        try:
            endpoint.signal(actor, {**payload, "ticket": proof})
        except ValueError:
            pass
        else:
            raise AssertionError("Wrong client")
    info = endpoint.signal("demo", payload)
    assert (
        info["session"] == "first"
        and info["offer"] == offer
        and info["candidates"] == [item.to_dict()]
    )
    endpoint.signal(
        "demo",
        {"op": "mic_answer", "session": "first", "ticket": ticket, "answer": answer},
    )
    endpoint.signal(
        "demo",
        {
            "op": "mic_ice",
            "session": "first",
            "ticket": ticket,
            "candidate": item.to_dict(),
        },
    )
    assert [m.as_dict()["type"] for m in mailbox] == ["answer", "candidate"]
    endpoint.close_webrtc_session("first")
    assert not endpoint.ticket and not endpoint.offer and not endpoint.ice
    print("Native audio-only handshake, ticket isolation and cancellation passed")


async def run(folder):
    await signaling()
    hass = await empty_home(folder)
    config = {
        "device_id": "demo",
        "satellite_id": "assist_satellite.desk",
        "pipeline_id": "demo",
    }
    entry = NS(
        data=config,
        entry_id="fixture",
        async_create_background_task=lambda _h, c, _n: asyncio.create_task(c),
    )
    pair = stt.PairedInput(entry, ({"native_assist": True}, True))
    pair.hass = hass
    pair.entity_id = "stt.demo"
    pair._check_site = lambda: None
    debug = NS(events=[])
    runtime = NS(
        device_audio_queues={},
        pipeline_debug={"demo": {"sim": debug}},
        pipeline_runs=NS(_pipeline_runs={"demo": {}}),
    )
    hass.data[stt.KEY_ASSIST_PIPELINE] = runtime
    user = NS(
        is_admin=True,
        is_active=True,
        id="owner",
        permissions=NS(check_entity=lambda *_: True),
    )
    room = {
        "device": "demo",
        "satellite": "assist_satellite.desk",
        "name": "Desk",
        "mute": "switch.desk_mute",
        "player": "media_player.desk",
        "button": "event.desk_press",
    }
    hass.states.async_set(room["mute"], "off")
    cfg = {"user_id": "owner", "rooms": {"desk": room}, "mode": "chime"}
    station = pair.intercom = ic.Intercom(pair, cfg, VOICE)
    hass.states.async_set(room["player"], "idle")
    hass.states.async_set(room["satellite"], "idle")
    station.state = lambda *_, **kwargs: (
        "busy" if hass.states.is_state(room["player"], "playing") else "ready"
    )
    assert station.permitted(user) and not station.permitted(
        NS(is_admin=False, is_active=True)
    )
    calls = []

    class Speaker:
        _is_announcing = False
        _ask_question_future = None
        _pipeline_task = None
        async_internal_ask_question = AssistSatelliteEntity.async_internal_ask_question
        async_internal_announce = AssistSatelliteEntity.async_internal_announce

        def _resolve_pipeline(self):
            return "demo"

        def async_set_context(self, context):
            assert context.user_id == "owner"

        def _set_state(self, state):
            pass

        async def _cancel_running_pipeline(self):
            assert self._pipeline_task is None

        async def _resolve_announcement_media_id(self, message, media_id, **kwargs):
            assert not message and media_id.startswith("http://127.0.0.1:")
            return media_id

        async def async_announce(self, url):
            async with ClientSession() as c, c.get(url) as response:
                assert response.status == 200
                assert (await response.read()).startswith(b"RIFF")
            proc = await asyncio.create_subprocess_exec(
                "ffmpeg",
                "-v",
                "error",
                "-i",
                url,
                "-f",
                "flac",
                "-ar",
                "48000",
                "-ac",
                "2",
                "-sample_fmt",
                "s16",
                "pipe:",
                stdout=asyncio.subprocess.PIPE,
            )
            data, _ = await proc.communicate()
            assert proc.returncode == 0 and data.startswith(b"fLaC")
            calls.append("announcement")

        async def async_start_conversation(self, url):
            await self.async_announce(url)
            run = NS(
                id="sim",
                start_stage="stt",
                end_stage="stt",
                device_id="demo",
                satellite_id=config["satellite_id"],
                pipeline=NS(stt_engine=pair.entity_id, prefer_local_intents=False),
            )
            drive = runtime.pipeline_runs._pipeline_runs["demo"]
            drive["sim"] = run
            debug.events.clear()

            async def frames():
                for i in range(25):
                    if i == 3:
                        debug.events.append(NS(type="stt-vad-start"))
                    frame = VOICE[640 * i : 640 * i + 640]
                    runtime.device_audio_queues["demo"].queue.put_nowait(frame)
                    yield frame

            result = await pair.async_process_audio_stream(None, frames())
            assert result.text == "intercom"
            self._ask_question_future.set_result(result.text)
            calls.append("answer")
            drive.clear()

    speaker = Speaker()
    station.satellite = lambda r: speaker

    class NoBridge:
        def close(self):
            pass

        async def open(self, *args):
            raise AssertionError("provider access")

    with (
        patch.object(
            hass, "auth", NS(async_get_user=AsyncMock(return_value=user)), create=True
        ),
        patch.object(stt, "Channel", NoBridge),
    ):
        for idx, mode in enumerate(["chime", "button", "send"]):
            station.hub.mode = mode
            key = str(idx) * 32
            station.hub.handle(
                "owner",
                {
                    "op": "send",
                    "call": key,
                    "target": "desk",
                    "reply": mode != "send",
                    "audio": base64.b64encode(VOICE).decode(),
                },
            )
            leg = station.hub.active.legs[0]
            if mode == "button":
                async with asyncio.timeout(3):
                    while leg.phase != "ringing" and not leg.task.done():
                        await asyncio.sleep(0.01)
                assert leg.phase == "ringing"
                # The stock acknowledgement begins shortly AFTER the event.
                hass.states.async_set(
                    room["button"], "press", {"event_type": "double_press"}
                )
                await asyncio.sleep(0.13)
                hass.states.async_set(room["player"], "playing")
                await asyncio.sleep(1.22)
                assert not leg.task.done(), (
                    f"reply ended during button sound: {leg.phase}"
                )
                hass.states.async_set(room["player"], "idle")
            await leg.task
            result = station.hub.handle("owner", {"op": "poll", "call": key})
            assert result["done"] and not runtime.device_audio_queues
            response = result["rooms"][0]
            print(mode, response["phase"], len(response.get("audio", "")))
            if mode == "send":
                assert "audio" not in response and response["phase"] == "sent"
            else:
                assert base64.b64decode(response["audio"]) == VOICE
            station.hub.handle("owner", {"op": "cancel", "call": key})
    assert calls == [
        "announcement",
        "answer",
        "announcement",
        "announcement",
        "answer",
        "announcement",
    ]
    print(
        "Real Core announcement and question methods, FFmpeg, local-only return and send-only passed"
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        asyncio.run(asyncio.wait_for(run(folder), timeout=18))
