"""Offline paired adapter protocol including a real mutually authenticated loopback."""

import asyncio
import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.handle import Handled

import test_live
from live import Turn
from live_session import tool_outputs
from live_tools import Tools, server_context
from music_catalog import select

sys.path.insert(
    0, str(Path(__file__).parent / "home_assistant/custom_components/jarvis_input")
)
from link import Channel, load_policy, station_targets


def cert(folder, role):
    name = f"voice-{role}.local"
    config = folder / "tls.cnf"
    config.write_text(
        "[req]\ndistinguished_name=dn\nx509_extensions=ext\n[dn]\n[ext]\n"
        f"subjectAltName=DNS:{name}\nbasicConstraints=critical,CA:FALSE\n"
    )
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-nodes",
            "-days",
            "1",
            "-newkey",
            "rsa:2048",
            "-sha256",
            "-subj",
            f"/CN={name}",
            "-config",
            str(config),
            "-keyout",
            str(folder / (role + ".key")),
            "-out",
            str(folder / (role + ".pem")),
        ],
        capture_output=True,
        check=True,
    )


def call(name="light_status", tag="one", args=None):
    return dict(
        type="function_call",
        name=name,
        call_id=tag,
        status="completed",
        arguments=json.dumps({"room": "Fixture A"} if args is None else args),
    )


class Validation(unittest.IsolatedAsyncioTestCase):
    def test_station_radio_transport_requires_explicit_opt_in(self):
        stream = "https://radio.example.org:8080/channel"
        sources = {"Jazz": stream, "Other": "https://example.org/clip.mp3"}
        policy = {"stations": sources}
        self.assertEqual(station_targets(policy), sources)
        targets = station_targets({**policy, "sonos_radio_stations": ["Jazz"]})
        self.assertEqual(
            targets["Jazz"], "x-rincon-mp3radio://radio.example.org:8080/channel"
        )
        self.assertEqual(targets["Other"], sources["Other"])
        self.assertEqual(sources["Jazz"], stream)
        for invalid in ("Jazz", [""], ["Unknown"], [None], True):
            with self.assertRaises(ValueError):
                station_targets({**policy, "sonos_radio_stations": invalid})

    def test_radio_transport_never_takes_unvalidated_addresses(self):
        for url in (
            "x-rincon-mp3radio://example.org/injected",
            "http://example.org/plain",
            "https://example.org/audio?private=1",
            "https://example.org/audio#fragment",
            "https://listener@example.org/audio",
            "https:///missing",
            None,
        ):
            with self.assertRaises(ValueError):
                station_targets({"stations": {"A": url}, "sonos_radio_stations": ["A"]})

    def test_source_match(self):
        item = "track/" + "a" * 22
        base = "https://open.spotify.com/"
        result = {
            "status": "completed",
            "output": [{"type": "message", "content": [{"text": base + item}]}],
        }
        self.assertIsNone(select(result, "track"))
        result["output"].append(
            {
                "type": "web_search_call",
                "action": {"sources": [{"url": base + "intl-en/" + item}]},
            }
        )
        self.assertEqual(select(result, "track"), item)
        self.assertIsNone(select(result, "album"))
        result["output"][1]["action"]["sources"][0]["url"] = (
            "https://example.org/" + base + item
        )
        self.assertIsNone(select(result, "track"))

    async def test_untrusted_parameters_and_failed_channel(self):
        handler = Tools(None, None, Turn(1, True, False), True, None)
        for payload in (
            {"action": "play", "spotify": "track/" + "b" * 22},
            {"action": "play", "volume": "1"},
            {"action": "set_volume"},
            {"action": "play", "room": False},
        ):
            self.assertEqual(
                (await handler.invoke("music", payload))["status"], "invalid"
            )
        self.assertEqual(handler.sequence, 0)

    async def test_duplicate_denied_before_any_call(self):
        tools = AsyncMock()
        with self.assertRaises(ValueError):
            _ = [
                i
                async for i in tool_outputs(
                    {},
                    [call("music", args={"action": "play"}), call()],
                    tools,
                    (),
                    set(),
                )
            ]
        tools.invoke.assert_not_awaited()

    async def test_no_effects_in_batch(self):
        # This exercises the legacy, unconfigured dispatcher. AsyncMock would
        # otherwise manufacture a review model when the attribute is read.
        tools = AsyncMock(effect_review=None)
        output = [
            i
            async for i in tool_outputs(
                {},
                [
                    call("music", args={"action": "pause"}),
                    call("music", "two", {"action": "play"}),
                ],
                tools,
                (),
                set(),
            )
        ]
        self.assertTrue(all("one_command" in r["output"] for r in output))
        tools.invoke.assert_not_awaited()


@unittest.skipUnless(
    shutil.which("openssl"), "OpenSSL CLI required for ephemeral test certificates"
)
class ChannelTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = test_live.LiveTests.asyncSetUp
    client = test_live.LiveTests.client
    read = test_live.LiveTests.read
    play = test_live.LiveTests.play

    def enable(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        cert(root, "adapter")
        cert(root, "bridge")
        self.bridge.tls = server_context(root)
        self.bridge.approved = ("Fixture A",)
        self.bridge.cfg.update(followups=True, playback=True)
        cfg = {**test_live.CTX, "host": "127.0.0.1", "port": self.port}
        (root / "policy.json").write_text(json.dumps(dict(cfg, room="Fixture A")))
        return cfg, load_policy(root, cfg)[1]

    async def test_secure_two_rounds_and_bound(self):
        cfg, tls = self.enable()
        self.bridge.paired_readings = True
        self.bridge.rooms = {
            "Fixture A": {"t": int(time.time()), "v": 60, "connected": True}
        }
        for depth in range(3):
            ch = Channel()
            await ch.open(cfg, tls)
            context = dict(test_live.CTX, can_listen=True, depth=depth, playback=True)
            if depth < 2:
                reading = {"t": int(time.time()), "v": 72, "connected": depth == 0}
                context["room_readings"] = {"Fixture A": reading, "Fixture B": reading}
            for item in (
                Transcribe(context=context),
                AudioStart(16000, 2, 1),
                AudioChunk(16000, 2, 1, test_live.PCM),
                AudioStop(),
            ):
                await ch.write(item.event())
            receipt = Transcript.from_event(await ch.read())
            self.assertEqual(receipt.context["listen_again"], depth < 2)
            fake = AsyncMock(
                side_effect=[
                    {"status": "ok", "on": ["Fixture B"]},
                    {"status": "sent"},
                    {"status": "ok", "state": "paused", "grouped": False},
                ]
            )
            worker = asyncio.create_task(ch.serve(receipt.text, fake))
            async with self.client() as c:
                await c.write_event(
                    Transcript(receipt.text, context=test_live.CTX).event()
                )
                reply = Handled.from_event(await c.read_event())
                self.assertEqual(reply.continue_conversation, depth < 2)
            p = self.peers[0]
            await asyncio.wait_for(p.answer.wait(), 1)
            p.answer.clear()
            request = p.sent[-1]["response"]
            self.assertEqual(
                {s["name"] for s in request["tools"]}, {"light_status", "music"}
            )
            self.assertNotIn("Fixture B", str(request))
            self.assertEqual('"Fixture A":72' in request["instructions"], depth == 0)
            self.assertNotIn('"Fixture A":60', request["instructions"])
            self.assertNotIn("You are read-only", request["instructions"])
            p.done([call("music", args={"action": "status"})])
            p.done([call("music", "two", {"action": "pause"})])
            p.delta()
            p.done()
            self.assertEqual(await self.read(reply.text), test_live.PCM)
            await asyncio.wait_for(worker, 2)
            self.assertEqual(
                [c.args for c in fake.await_args_list],
                [
                    ("music", {"action": "status"}),
                    ("music", {"action": "pause"}),
                    ("music", {"action": "status"}),
                ],
            )
            results = [
                json.loads(e["item"]["output"])
                for e in p.sent
                if e["type"] == "conversation.item.create"
                and e["item"].get("type") == "function_call_output"
            ]
            self.assertEqual(results[-1]["status"], "sent")
            self.assertEqual(results[-1]["playback"]["state"], "paused")
            self.assertEqual(p.sent[-1]["response"]["tool_choice"], "none")
            p.answer.clear()
            self.assertNotIn("Fixture B", self.log.getvalue())
            self.assertNotIn(receipt.text, self.log.getvalue())

    async def test_cross_topic_lookups_stay_local(self):
        handler = Tools(None, None, Turn(1, True, False), True, None)
        handler.domain = "light_status"
        result = await handler.invoke("music", {"action": "status"})
        self.assertEqual(result["status"], "one_topic_per_turn")
        self.assertEqual(handler.sequence, 0)

    async def test_house_tools_require_both_ends(self):
        cfg, tls = self.enable()
        for i, (client, server) in enumerate(
            ((True, False), (False, True), (True, True))
        ):
            self.bridge.cfg["native_assist"] = server
            ch = Channel()
            await ch.open(cfg, tls)
            context = dict(
                test_live.CTX,
                can_listen=True,
                depth=0,
                playback=True,
                native_assist=client,
            )
            for item in (
                Transcribe(context=context),
                AudioStart(16000, 2, 1),
                AudioChunk(16000, 2, 1, test_live.PCM),
                AudioStop(),
            ):
                await ch.write(item.event())
            receipt = Transcript.from_event(await ch.read())
            fake = AsyncMock(
                return_value={"status": "ok", "name": "Synthetic sensitive label"}
            )
            worker = asyncio.create_task(ch.serve(receipt.text, fake))
            async with self.client() as c:
                await c.write_event(
                    Transcript(receipt.text, context=test_live.CTX).event()
                )
                reply = Handled.from_event(await c.read_event())
            p = self.peers[0]
            await asyncio.wait_for(p.answer.wait(), 1)
            p.answer.clear()
            request = p.sent[-1]["response"]
            names = {s["name"] for s in request["tools"]}
            self.assertEqual("home_status" in names, client and server)
            self.assertNotIn("Synthetic sensitive label", str(request))
            if client and server:
                p.done([call("home_status", "a", {"topic": "occupancy"})])
                p.done(
                    [
                        call(
                            "home_control",
                            "b",
                            {
                                "steps": [
                                    {"kind": "fan", "room": "here", "action": "on"}
                                ]
                            },
                        )
                    ]
                )
            p.delta()
            p.done()
            self.assertEqual(await self.read(reply.text), test_live.PCM)
            await asyncio.wait_for(worker, 2)
            self.assertEqual(fake.await_count, 2 if i == 2 else 0)
            p.answer.clear()
            self.assertNotIn("Synthetic sensitive label", self.log.getvalue())

    async def test_video_over_paired_connection(self):
        from video_catalog import Match, VideoCatalog

        cfg, tls = self.enable()
        self.bridge.cfg["native_assist"] = True
        self.bridge.video = VideoCatalog("unused", "offline", [])
        path = "us/movie/snow-clock/umc.cmc.1234567890abcd"
        self.bridge.video.find = AsyncMock(
            return_value=[
                Match("Snow Clock", 1996, "Apple TV", path, "streaming_option")
            ]
        )
        ch = Channel()
        await ch.open(cfg, tls)
        ctx = dict(
            test_live.CTX,
            native_assist=True,
            playback=True,
            depth=0,
            video_enabled=True,
        )
        for item in (
            Transcribe(context=ctx),
            AudioStart(16000, 2, 1),
            AudioChunk(16000, 2, 1, test_live.PCM),
            AudioStop(),
        ):
            await ch.write(item.event())
        receipt = Transcript.from_event(await ch.read())
        fake = AsyncMock(
            side_effect=[
                {"status": "ok", "apps": ["Apple TV", "Netflix"]},
                {"status": "ok", "playing": True},
            ]
        )
        worker = asyncio.create_task(ch.serve(receipt.text, fake))
        async with self.client() as client:
            await client.write_event(
                Transcript(receipt.text, context=test_live.CTX).event()
            )
            reply = Handled.from_event(await client.read_event())
        peer = self.peers[0]
        await asyncio.wait_for(peer.answer.wait(), 1)
        request = peer.sent[-1]["response"]
        self.assertIn("video", {s["name"] for s in request["tools"]})
        peer.done(
            [
                call(
                    "video",
                    args={"action": "play_title", "query": "Snow Clock", "room": "Den"},
                )
            ]
        )
        peer.delta()
        peer.done()
        self.assertEqual(await self.read(reply.text), test_live.PCM)
        await asyncio.wait_for(worker, 2)
        self.assertEqual(
            [c.args[1]["action"] for c in fake.await_args_list],
            ["video_apps", "launch_title"],
        )
        self.assertEqual(fake.await_args_list[-1].args[1]["path"], path)
        self.assertNotIn(path, str(peer.sent))
        self.assertEqual(peer.sent[-1]["response"]["tool_choice"], "none")

    async def overlap_input(
        self,
        cfg,
        tls,
        identity,
        room,
        depth=0,
        *,
        plans=False,
        media_programs=False,
        programs=False,
        combined=False,
        tv_audio=None,
        viewing=None,
        level=None,
        exit_version=None,
        movie=None,
        receiver=None,
        lighting=None,
        position=None,
        related=None,
    ):
        ch = Channel()
        await ch.open(cfg, tls)
        self.addCleanup(ch.close)
        ctx = dict(
            identity,
            voice_area=room,
            room_plan_version=1 if plans else None,
            room_media_version=1 if media_programs else None,
            room_program_version=1 if programs else None,
            combined_control_version=1 if combined else None,
            tv_volume_version=tv_audio,
            viewing_version=viewing,
            movie_volume_version=level,
            exit_path_version=exit_version,
            movie_night_version=movie,
            receiver_version=receiver,
            lighting_version=lighting,
            tv_position_version=position,
            related_rooms=related,
            depth=depth,
            native_assist=True,
            playback=True,
            can_listen=True,
        )
        for item in (
            Transcribe(context=ctx),
            AudioStart(16000, 2, 1),
            AudioChunk(16000, 2, 1, test_live.PCM),
            AudioStop(),
        ):
            await ch.write(item.event())
        event = await ch.read()
        self.assertTrue(Transcript.is_type(event.type), event.type)
        receipt = Transcript.from_event(event)
        fake = AsyncMock(return_value={"status": "ok", "state": "idle"})
        worker = asyncio.create_task(ch.serve(receipt.text, fake))
        self.addCleanup(worker.cancel)
        return receipt.text, fake, worker

    async def test_paired_web_evidence_has_no_adapter_or_follow_on_capability(self):
        from diagnostics import Dialog
        from test_public_lookup import ARGS, result
        from public_lookup import PublicLookup
        from unittest.mock import patch

        cfg, tls = self.enable()
        self.bridge.cfg.update(
            recover_context=True,
            follow_device_area=True,
            assigned_voice_pe=True,
            native_assist=True,
        )
        self.bridge.dialog = Dialog(90, None, True)
        self.bridge.provider.transcribe = True
        self.bridge.public_lookup = PublicLookup("fake", "model", [])
        ref, fx, worker = await self.overlap_input(
            cfg, tls, test_live.CTX, "Fixture West", viewing=3, combined=True
        )
        token = await test_live.LiveTests.pair(self, ref, test_live.CTX)
        peer = self.peers[0]
        await asyncio.wait_for(peer.answer.wait(), 1)
        prompt = peer.sent[-1]["response"]
        self.assertIn("web_lookup", [s["name"] for s in prompt["tools"]])
        self.assertIn("public work lookup", prompt["instructions"])
        peer.queue.put_nowait(
            {"type": "input_audio_buffer.committed", "item_id": "lookup"}
        )
        peer.queue.put_nowait(
            {
                "type": "conversation.item.input_audio_transcription.completed",
                "item_id": "lookup",
                "transcript": "What is that lighthouse film with a star from a space opera?",
            }
        )
        with patch("public_lookup.fetch", return_value=result()) as fetch:
            peer.done([call("web_lookup", "findit", ARGS)])
            peer.delta()
            peer.done()
            self.assertEqual(await self.read(token), test_live.PCM)
            await asyncio.wait_for(worker, 2)
            fetch.assert_called_once()
        fx.assert_not_awaited()
        self.assertEqual(peer.sent[-1]["response"]["tools"], [])
        self.assertEqual(peer.sent[-1]["response"]["tool_choice"], "none")
        self.assertIn("Night Harbour", str(peer.sent[-2]))
        self.assertNotIn("https://", str(peer.sent[-2]))

    async def test_receiver_command_requires_fresh_paired_capability(self):
        from diagnostics import Dialog

        cfg, tls = self.enable()
        self.bridge.cfg.update(
            recover_context=True,
            follow_device_area=True,
            assigned_voice_pe=True,
            native_assist=True,
            room_programs=True,
        )
        self.bridge.dialog = Dialog(90, None, True)
        self.bridge.provider.transcribe = True
        ref, fx, worker = await self.overlap_input(
            cfg,
            tls,
            test_live.CTX,
            "Fixture West",
            combined=True,
            programs=True,
            media_programs=True,
            tv_audio=1,
            viewing=3,
            receiver=1,
        )
        fx.return_value = dict(status="ok", confirmed=True, muted=True, source="ps5")
        token = await test_live.LiveTests.pair(self, ref, test_live.CTX)
        peer = self.peers[0]
        await asyncio.wait_for(peer.answer.wait(), 1)
        req = peer.sent[-1]["response"]
        self.assertIn("tv_volume", {x["name"] for x in req["tools"]})
        self.assertIn("discrete mute", req["instructions"])
        peer.queue.put_nowait(
            {"type": "input_audio_buffer.committed", "item_id": "film"}
        )
        peer.queue.put_nowait(
            {
                "type": "conversation.item.input_audio_transcription.completed",
                "item_id": "film",
                "transcript": "Mute the PlayStation.",
            }
        )
        peer.done([call("tv_volume", "film", {"action": "mute"})])
        peer.delta()
        peer.done()
        self.assertEqual(await self.read(token), test_live.PCM)
        await asyncio.wait_for(worker, 2)
        fx.assert_awaited_once_with(
            "tv_volume", {"action": "mute", "room": "here", "source": "ps5"}
        )

    async def test_saving_lights_requires_fresh_paired_capability(self):
        from diagnostics import Dialog

        cfg, tls = self.enable()
        self.bridge.cfg.update(
            recover_context=True,
            follow_device_area=True,
            assigned_voice_pe=True,
            native_assist=True,
            room_programs=True,
        )
        self.bridge.dialog = Dialog(90, None, True)
        self.bridge.provider.transcribe = True
        ref, fx, worker = await self.overlap_input(
            cfg,
            tls,
            test_live.CTX,
            "Fixture West",
            combined=True,
            programs=True,
            media_programs=True,
            tv_audio=1,
            viewing=3,
            lighting=1,
        )
        fx.return_value = dict(status="ok", saved=True, scope="lights")
        token = await test_live.LiveTests.pair(self, ref, test_live.CTX)
        peer = self.peers[0]
        await asyncio.wait_for(peer.answer.wait(), 1)
        req = peer.sent[-1]["response"]
        self.assertIn("room_lighting", {x["name"] for x in req["tools"]})
        self.assertIn("For remembered lights use room_lighting", req["instructions"])
        peer.queue.put_nowait(
            {"type": "input_audio_buffer.committed", "item_id": "film"}
        )
        peer.queue.put_nowait(
            {
                "type": "conversation.item.input_audio_transcription.completed",
                "item_id": "film",
                "transcript": "Save these lights as Reading.",
            }
        )
        peer.done(
            [call("room_lighting", "film", {"action": "save", "name": "reading"})]
        )
        peer.delta()
        peer.done()
        self.assertEqual(await self.read(token), test_live.PCM)
        await asyncio.wait_for(worker, 2)
        fx.assert_awaited_once_with(
            "room_lighting", {"action": "save", "name": "reading"}
        )

    async def test_precise_seek_requires_fresh_paired_capability(self):
        from diagnostics import Dialog

        cfg, tls = self.enable()
        self.bridge.cfg.update(
            recover_context=True,
            follow_device_area=True,
            assigned_voice_pe=True,
            native_assist=True,
            room_programs=True,
        )
        self.bridge.dialog = Dialog(90, None, True)
        self.bridge.provider.transcribe = True
        ref, fx, worker = await self.overlap_input(
            cfg,
            tls,
            test_live.CTX,
            "Fixture West",
            combined=True,
            programs=True,
            media_programs=True,
            tv_audio=1,
            viewing=3,
            position=1,
        )
        fx.return_value = dict(status="ok", confirmed=True, position_seconds=75)
        token = await test_live.LiveTests.pair(self, ref, test_live.CTX)
        peer = self.peers[0]
        await asyncio.wait_for(peer.answer.wait(), 1)
        req = peer.sent[-1]["response"]
        self.assertIn("tv_position", {x["name"] for x in req["tools"]})
        self.assertIn("Use tv_position", req["instructions"])
        peer.queue.put_nowait(
            {"type": "input_audio_buffer.committed", "item_id": "film"}
        )
        peer.queue.put_nowait(
            {
                "type": "conversation.item.input_audio_transcription.completed",
                "item_id": "film",
                "transcript": "I missed that, can you go back 15 seconds?",
            }
        )
        peer.done([call("tv_position", "film", {"action": "back", "seconds": 15})])
        peer.delta()
        peer.done()
        self.assertEqual(await self.read(token), test_live.PCM)
        await asyncio.wait_for(worker, 2)
        fx.assert_awaited_once_with("tv_position", {"action": "back", "seconds": 15})

    async def test_movie_session_requires_fresh_paired_capability(self):
        from diagnostics import Dialog

        cfg, tls = self.enable()
        self.bridge.cfg.update(
            recover_context=True,
            follow_device_area=True,
            assigned_voice_pe=True,
            native_assist=True,
            room_programs=True,
        )
        self.bridge.dialog = Dialog(90, None, True)
        self.bridge.provider.transcribe = True
        ref, fx, worker = await self.overlap_input(
            cfg,
            tls,
            test_live.CTX,
            "Fixture West",
            combined=True,
            programs=True,
            media_programs=True,
            tv_audio=1,
            viewing=3,
            level=1,
            exit_version=1,
            lighting=1,
            movie=1,
        )
        fx.return_value = dict(
            status="sent", phase="starting", confirmed=["start_requested"]
        )
        token = await test_live.LiveTests.pair(self, ref, test_live.CTX)
        peer = self.peers[0]
        await asyncio.wait_for(peer.answer.wait(), 1)
        req = peer.sent[-1]["response"]
        self.assertIn("movie_volume", {x["name"] for x in req["tools"]})
        self.assertIn("exit_path", {x["name"] for x in req["tools"]})
        self.assertIn("use exit_path alone", req["instructions"])
        self.assertIn("Use movie_volume alone", req["instructions"])
        self.assertIn("movie_night", {x["name"] for x in req["tools"]})
        self.assertIn("movie_night start", req["instructions"])
        peer.queue.put_nowait(
            {"type": "input_audio_buffer.committed", "item_id": "film"}
        )
        peer.queue.put_nowait(
            {
                "type": "conversation.item.input_audio_transcription.completed",
                "item_id": "film",
                "transcript": "Let's watch Netflix. Set everything up for a movie.",
            }
        )
        peer.done([call("movie_night", "film", {"action": "start"})])
        peer.delta()
        peer.done()
        self.assertEqual(await self.read(token), test_live.PCM)
        await asyncio.wait_for(worker, 2)
        fx.assert_awaited_once_with(
            "movie_night", {"action": "start", "app": "Netflix"}
        )
        brief = peer.sent[-1]["response"]
        self.assertIn('Speak exactly "Setting up movie night."', brief["instructions"])
        self.assertEqual(brief["tools"], [])

    async def test_program_roundtrip_uses_authenticated_origin(self):
        from diagnostics import Dialog

        cfg, tls = self.enable()
        self.bridge.cfg.update(
            recover_context=True,
            follow_device_area=True,
            assigned_voice_pe=True,
            native_assist=True,
            room_programs=True,
        )
        self.bridge.dialog = Dialog(90, None, True)
        self.bridge.provider.transcribe = True
        ref, fx, worker = await self.overlap_input(
            cfg,
            tls,
            test_live.CTX,
            "Fixture West",
            combined=True,
            programs=True,
            media_programs=True,
            tv_audio=1,
            viewing=3,
        )
        light = {"kind": "light", "action": "on"}
        view = {"kind": "viewing", "action": "end", "source": "current"}
        fx.side_effect = [
            {"status": "prepared", "facts": {}},
            {
                "status": "partial",
                "steps": [
                    dict(light, status="ok", confirmed=2, targets=2),
                    dict(
                        view,
                        status="sent",
                        source="apple_tv",
                        playback="paused",
                        service_off=True,
                        projector_off=True,
                        stow_signals=True,
                    ),
                ],
            },
        ]
        token = await test_live.LiveTests.pair(self, ref, test_live.CTX)
        peer = self.peers[0]
        await asyncio.wait_for(peer.answer.wait(), 1)
        req = peer.sent[-1]["response"]
        specs = {x["name"]: x for x in req["tools"]}
        step_fields = specs["room_program"]["parameters"]["properties"]["steps"][
            "items"
        ]["properties"]
        self.assertIn("tv_volume", step_fields["kind"]["enum"])
        self.assertIn("open_app", step_fields["action"]["enum"])
        self.assertIn("room_program", specs)
        self.assertNotIn("tv_position", specs)
        self.assertNotIn("exit_path", specs)
        self.assertNotIn("movie_volume", specs)
        self.assertNotIn("room_lighting", specs)
        self.assertNotIn("movie_night", specs)
        self.assertIn("stopwatch", specs)
        self.assertNotIn("end ALONE", req["instructions"])
        self.assertEqual(specs["find_tv_app"]["parameters"]["required"], ["app"])
        peer.queue.put_nowait(
            {"type": "input_audio_buffer.committed", "item_id": "fixture"}
        )
        peer.queue.put_nowait(
            {
                "type": "conversation.item.input_audio_transcription.completed",
                "item_id": "fixture",
                "transcript": "Put the lights on and switch off the film.",
            }
        )
        peer.done([call("room_program", "p", {"steps": [light, view]})])
        peer.delta()
        peer.done()
        self.assertEqual(await self.read(token), test_live.PCM)
        await asyncio.wait_for(worker, 2)
        self.assertEqual(
            [x.args for x in fx.await_args_list],
            [
                (
                    "room_prepare",
                    {
                        "steps": [
                            dict(light, room="here"),
                            dict(view, source="apple_tv"),
                        ]
                    },
                ),
                ("room_run", {"indices": [0, 1]}),
            ],
        )
        self.assertIn("Done.", peer.sent[-1]["response"]["instructions"])
        self.assertEqual(peer.sent[-1]["response"]["tool_choice"], "none")

    async def test_volume_uses_one_scoped_request_without_sonos(self):
        from diagnostics import Dialog

        cfg, tls = self.enable()
        self.bridge.cfg["recover_context"] = True
        self.bridge.dialog = Dialog(90, None, True)
        self.bridge.provider.transcribe = True
        self.bridge.cfg.update(
            follow_device_area=True, assigned_voice_pe=True, native_assist=True
        )
        ref, fx, worker = await self.overlap_input(
            cfg,
            tls,
            test_live.CTX,
            "West Bedroom",
            tv_audio=1,
            related=["West Bathroom", "West Hallway"],
        )
        fx.return_value = {
            "status": "ok",
            "source": "apple_tv",
            "before": 38,
            "level": 35,
            "confirmed": True,
        }
        token = await test_live.LiveTests.pair(self, ref, test_live.CTX)
        peer = self.peers[0]
        await asyncio.wait_for(peer.answer.wait(), 1)
        req = peer.sent[-1]["response"]
        self.assertIn("tv_volume", [x["name"] for x in req["tools"]])
        self.assertIn("notches", req["instructions"])
        self.assertIn("West Bathroom", req["instructions"])
        self.assertIn("West Hallway", req["instructions"])
        self.assertIn("before asking", req["instructions"])
        self.assertNotIn("Guest West Bathroom", req["instructions"])
        peer.queue.put_nowait(
            {"type": "input_audio_buffer.committed", "item_id": "volume"}
        )
        peer.queue.put_nowait(
            {
                "type": "conversation.item.input_audio_transcription.completed",
                "item_id": "volume",
                "transcript": "Turn it down three.",
            }
        )
        peer.done([call("tv_volume", "v", {"action": "down", "value": 3})])
        peer.delta()
        peer.done()
        self.assertEqual(await self.read(token), test_live.PCM)
        await asyncio.wait_for(worker, 2)
        fx.assert_awaited_once_with(
            "tv_volume", {"action": "down", "value": 3, "room": "here"}
        )
        outputs = [
            v["item"] for v in peer.sent if v["type"] == "conversation.item.create"
        ]
        self.assertEqual(json.loads(outputs[0]["output"])["level"], 35)
        self.assertEqual(peer.sent[-1]["response"]["tool_choice"], "none")

        # On the same authenticated audio path, opt in separately for shutdown.
        # The final caption can arrive after the model asks for a tool.
        self.assertNotIn("viewing_session", [tool["name"] for tool in req["tools"]])
        peer.answer.clear()
        ref, fx, worker = await self.overlap_input(
            cfg,
            tls,
            test_live.CTX,
            "West Bedroom",
            tv_audio=1,
            viewing=1,
            combined=True,
        )
        fx.return_value = {
            "status": "sent",
            "source": "apple_tv",
            "playback": "paused",
            "stow_signals": False,
            "service_off": True,
            "projector_off": False,
        }
        token = await test_live.LiveTests.pair(self, ref, test_live.CTX)
        await asyncio.wait_for(peer.answer.wait(), 1)
        req = peer.sent[-1]["response"]
        self.assertIn("viewing_session", [tool["name"] for tool in req["tools"]])
        self.assertIn("finish watching", req["instructions"])
        peer.queue.put_nowait(
            {"type": "input_audio_buffer.committed", "item_id": "view"}
        )
        peer.done([call("viewing_session", "finish", {"action": "end"})])
        await asyncio.sleep(0.04)
        fx.assert_not_awaited()
        peer.queue.put_nowait(
            {
                "type": "conversation.item.input_audio_transcription.completed",
                "item_id": "view",
                "transcript": "Turn the Apple TV off, please.",
            }
        )
        peer.delta()
        peer.done()
        self.assertEqual(await self.read(token), test_live.PCM)
        await asyncio.wait_for(worker, 2)
        fx.assert_awaited_once_with(
            "viewing_session", {"action": "end", "source": "apple_tv"}
        )
        self.assertEqual(peer.sent[-1]["response"]["tool_choice"], "none")

        brief = peer.sent[-1]["response"]
        self.assertIn('Speak exactly "Switching off."', brief["instructions"])
        self.assertEqual(brief["tools"], [])

        # Reuse the socket with a newly commissioned startup profile. Even an
        # old model wake call needs affirmative speech and uses the room service.
        peer.answer.clear()
        ref, fx, worker = await self.overlap_input(
            cfg, tls, test_live.CTX, "West Bedroom", viewing=3, combined=True
        )
        fx.return_value = dict(
            status="sent",
            source="apple_tv",
            selected=False,
            service_off=True,
            projector_off=True,
            stow_signals=True,
        )
        token = await test_live.LiveTests.pair(self, ref, test_live.CTX)
        await asyncio.wait_for(peer.answer.wait(), 1)
        prompt = peer.sent[-1]["response"]
        self.assertIn("viewing_session start", prompt["instructions"])
        self.assertNotIn("It targets the Apple TV only", prompt["instructions"])
        menu = next(x for x in prompt["tools"] if x["name"] == "viewing_session")
        self.assertIn("start", menu["parameters"]["properties"]["action"]["enum"])
        peer.queue.put_nowait(
            {"type": "input_audio_buffer.committed", "item_id": "start"}
        )
        peer.queue.put_nowait(
            {
                "type": "conversation.item.input_audio_transcription.completed",
                "item_id": "start",
                "transcript": "Turn on the West Bedroom Apple TV, please.",
            }
        )
        peer.done([call("television", "startup", {"action": "wake"})])
        peer.delta()
        peer.done()
        self.assertEqual(await self.read(token), test_live.PCM)
        await asyncio.wait_for(worker, 2)
        fx.assert_awaited_once_with(
            "viewing_session", {"action": "start", "source": "apple_tv"}
        )
        brief = peer.sent[-1]["response"]
        self.assertIn('Speak exactly "Starting Apple TV."', brief["instructions"])
        self.assertEqual(brief["tools"], [])

        # A second satellite opts in to fixed displays only. A successful
        # outcome gets a single acknowledgment. A read on the reused socket
        # gets its own instructions, even if the room was already off.
        other = {"device_id": "a" * 32, "satellite_id": "assist_satellite.other"}
        for idx, action in enumerate(("end", "status")):
            ref, fx, worker = await self.overlap_input(
                cfg, tls, other, "Study", viewing=2, combined=True
            )
            fx.return_value = {
                "status": "sent" if not idx else "ok",
                "service_off": True,
                "tv_off": True,
                "receiver_off": True,
                "source": "apple_tv",
                "playback": "idle",
                "already": bool(idx),
            }
            token = await test_live.LiveTests.pair(self, ref, other)
            wall = self.peers[-1]
            self.assertIsNot(wall, peer)
            await asyncio.wait_for(wall.answer.wait(), 1)
            prompt = wall.sent[-1]["response"]
            self.assertIn("fixed TV", prompt["instructions"])
            self.assertNotIn("viewing_session start", prompt["instructions"])
            self.assertNotIn("projector", prompt["instructions"])
            menu = next(x for x in prompt["tools"] if x["name"] == "viewing_session")
            sources = menu["parameters"]["properties"]["source"]["enum"]
            self.assertIn("switch", sources)
            self.assertNotIn("ps5", sources)
            wall.queue.put_nowait(
                {"type": "input_audio_buffer.committed", "item_id": action}
            )
            wall.queue.put_nowait(
                {
                    "type": "conversation.item.input_audio_transcription.completed",
                    "item_id": action,
                    "transcript": "Turn off the Apple TV."
                    if not idx
                    else "Is the TV still on?",
                }
            )
            wall.done(
                [
                    call(
                        "viewing_session",
                        action,
                        {"action": action, "source": "apple_tv"},
                    )
                ]
            )
            wall.delta()
            wall.done()
            self.assertEqual(await self.read(token), test_live.PCM)
            await asyncio.wait_for(worker, 2)
            fx.assert_awaited_once_with(
                "viewing_session", {"action": action, "source": "apple_tv"}
            )
            brief = wall.sent[-1]["response"]
            if not idx:
                self.assertIn('Speak exactly "Done."', brief["instructions"])
                self.assertEqual(brief["tools"], [])
                wall.answer.clear()
            else:
                self.assertNotIn('Speak exactly "Done."', brief["instructions"])
                self.assertIn("fixed TV", brief["instructions"])
        self.assertEqual(len(self.peers), 2)

    async def test_combined_control_one_envelope_after_three_reads(self):
        cfg, tls = self.enable()
        self.bridge.cfg.update(
            follow_device_area=True, assigned_voice_pe=True, native_assist=True
        )
        ref, fx, worker = await self.overlap_input(
            cfg, tls, test_live.CTX, "Study", combined=True
        )
        fx.side_effect = [
            {"status": "ok"},
            {"status": "ok"},
            {"status": "ok", "state": "paused"},
            {
                "status": "ok",
                "home_control": {"status": "ok", "confirmed": 2, "targets": 2},
                "television": {"status": "ok", "_binding": "5" * 64, "_area": "Study"},
            },
        ]
        token = await test_live.LiveTests.pair(self, ref, test_live.CTX)
        peer = self.peers[0]
        await asyncio.wait_for(peer.answer.wait(), 1)
        self.assertIn(
            "exactly these two calls", peer.sent[-1]["response"]["instructions"]
        )
        self.assertIn("power-off", peer.sent[-1]["response"]["instructions"])
        peer.done(
            [
                call("home_status", "a", {"topic": "rooms"}),
                call("home_status", "b", {"topic": "devices", "room": "here"}),
                call("television", "c", {"action": "status"}),
            ]
        )
        steps = [{"kind": "light", "action": "off", "room": "Landing"}]
        peer.done(
            [
                call("home_control", "d", {"steps": steps}),
                call("television", "e", {"action": "resume"}),
            ]
        )
        peer.delta()
        peer.done()
        self.assertEqual(await self.read(token), test_live.PCM)
        await asyncio.wait_for(worker, 2)
        self.assertEqual(fx.await_count, 4)
        self.assertEqual(
            fx.await_args.args,
            (
                "combined_control",
                {
                    "home_control": {"steps": steps},
                    "television": {"action": "resume", "room": "here"},
                },
            ),
        )
        outputs = [
            v["item"] for v in peer.sent if v["type"] == "conversation.item.create"
        ]
        self.assertEqual([v["call_id"] for v in outputs], list("abcde"))
        self.assertEqual(
            json.loads(outputs[-1]["output"])["verified_playback"], "playing"
        )
        self.assertNotIn("verified_playback", json.loads(outputs[2]["output"]))
        self.assertTrue(all(json.loads(v["output"])["status"] == "ok" for v in outputs))
        self.assertNotIn("_binding", str(peer.sent))
        self.assertEqual(peer.sent[-1]["response"]["tool_choice"], "none")

    async def test_learning_over_paired_link_with_a_second_room(self):
        from diagnostics import Dialog
        from fast_control import CHIME
        from test_room_skills import AREA, ASK, OFF, STAMP, receipt
        from room_skills import Learning

        cfg, tls = self.enable()
        book = Learning(
            Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        )
        self.bridge.learning = book
        self.bridge.cfg.update(
            follow_device_area=True,
            assigned_voice_pe=True,
            native_assist=True,
            recover_context=True,
        )
        self.bridge.dialog = Dialog(90, None, True)
        self.bridge.provider.transcribe = True
        pair = test_live.LiveTests.pair

        async def transcribed(peer, ident, words):
            await asyncio.wait_for(peer.answer.wait(), 1)
            peer.queue.put_nowait(
                {"type": "input_audio_buffer.committed", "item_id": ident}
            )
            peer.queue.put_nowait(
                {
                    "type": "conversation.item.input_audio_transcription.completed",
                    "item_id": ident,
                    "transcript": words,
                }
            )

        # First authenticated turn needs the ordinary planner and a verified readback.
        ref, fx, job = await self.overlap_input(
            cfg, tls, test_live.CTX, AREA, plans=True
        )
        fx.return_value = receipt(OFF)
        token = await pair(self, ref, test_live.CTX)
        primary = self.peers[0]
        await transcribed(primary, "first", ASK)
        primary.done([call("home_control", args={"steps": OFF.steps})])
        primary.delta()
        primary.done()
        self.assertEqual(await self.read(token), test_live.PCM)
        await asyncio.wait_for(job, 1)
        fx.assert_awaited_once_with("home_control", {"steps": OFF.steps})
        self.assertNotIn(STAMP, json.dumps(primary.sent))
        # The bridge persists learning off the audio path. Wait for that commit
        # before opening a second connection, including on a slow CI filesystem.
        async with asyncio.timeout(2):
            await asyncio.gather(*tuple(self.bridge.jobs))
        self.assertTrue(book.available(AREA))

        # A second satellite must not inherit the same implicit command.
        other = {"device_id": "a" * 32, "satellite_id": "assist_satellite.other"}
        primary.answer.clear()
        a, fa, wa = await self.overlap_input(cfg, tls, test_live.CTX, AREA, plans=True)
        b, fb, wb = await self.overlap_input(cfg, tls, other, "Left Wing", plans=True)
        fa.return_value = receipt(OFF)
        rb = await pair(self, b, other)
        ra = await pair(self, a, test_live.CTX)
        peer = self.peers[-1]
        await transcribed(peer, "other", ASK)
        # Send the second caption as soon as audio commits, before a new response.
        async with asyncio.timeout(1):
            while (
                len(
                    [
                        m
                        for m in primary.sent
                        if m["type"] == "input_audio_buffer.commit"
                    ]
                )
                < 2
            ):
                await asyncio.sleep(0.001)
        primary.queue.put_nowait(
            {"type": "input_audio_buffer.committed", "item_id": "second"}
        )
        primary.queue.put_nowait(
            {
                "type": "conversation.item.input_audio_transcription.completed",
                "item_id": "second",
                "transcript": ASK,
            }
        )
        self.assertEqual(await self.read(ra), CHIME)
        fa.assert_awaited_once_with(
            "home_control", {"steps": OFF.steps, "_expect": STAMP}
        )
        await asyncio.wait_for(wa, 1)
        fb.assert_not_awaited()
        peer.delta()
        peer.done()
        self.assertEqual(await self.read(rb), test_live.PCM)
        await asyncio.wait_for(wb, 1)
        async with asyncio.timeout(2):
            await asyncio.gather(*tuple(self.bridge.jobs))
        report = book.report()["skills"][0]
        self.assertTrue(report["fast"])
        self.assertEqual(report["attempts"], 2)

    async def test_simultaneous_devices(self):
        import base64

        from diagnostics import Dialog

        cfg, tls = self.enable()
        first = test_live.CTX
        other = {"device_id": "a" * 32, "satellite_id": "assist_satellite.other"}
        self.bridge.cfg.update(
            follow_device_area=True,
            assigned_voice_pe=True,
            native_assist=True,
            recover_context=True,
        )
        self.bridge.dialog = Dialog(60, None, True)
        a, fa, wa = await self.overlap_input(cfg, tls, first, "Den")
        b, fb, wb = await self.overlap_input(cfg, tls, other, "Loft")
        pair = test_live.LiveTests.pair
        rb = await pair(self, b, other)
        ra = await pair(self, a, first)
        self.assertNotEqual(ra, rb)
        p, q = self.peers
        for peer, room in [(p, "Den"), (q, "Loft")]:
            await asyncio.wait_for(peer.answer.wait(), 1)
            self.assertIn(
                '"area": "' + room + '"', peer.sent[-1]["response"]["instructions"]
            )
        self.assertNotEqual(
            self.bridge.current.trace.data["session"],
            self.bridge.sessions[other["device_id"]].current.trace.data["session"],
        )
        q.done([call("television", args={"action": "status"})])
        distinct = b"\x20\x00" * 2400
        q.queue.put_nowait(
            dict(
                type="response.output_audio.delta",
                delta=base64.b64encode(distinct).decode(),
            )
        )
        q.done()
        self.assertEqual(await self.read(rb), distinct)
        await asyncio.wait_for(wb, 1)
        fb.assert_awaited_once_with("television", {"action": "status", "room": "here"})
        fa.assert_not_awaited()
        self.assertFalse(wa.done())
        q.answer.clear()
        b2, _, w2 = await self.overlap_input(cfg, tls, other, "Loft", 1)
        r2 = await pair(self, b2, other)
        await asyncio.wait_for(q.answer.wait(), 1)
        self.assertEqual(len(self.peers), 2)
        self.assertTrue(self.bridge.sessions[other["device_id"]].current.reused)
        p.delta()
        p.done()
        self.assertEqual(await self.read(ra), test_live.PCM)
        await asyncio.wait_for(wa, 1)
        q.delta()
        q.done()
        self.assertEqual(await self.read(r2), test_live.PCM)
        await asyncio.wait_for(w2, 1)
        self.assertEqual(len(self.bridge.calls), 3)
        self.assertEqual(self.bridge.sequence, 3)

    async def test_overlap_rejects_wrong_identity_and_preserves_other_device(self):
        cfg, tls = self.enable()
        other = {"device_id": "a" * 32, "satellite_id": "assist_satellite.other"}
        self.bridge.cfg.update(
            follow_device_area=True, assigned_voice_pe=True, native_assist=True
        )
        a, _, wa = await self.overlap_input(cfg, tls, test_live.CTX, "Den")
        b, _, wb = await self.overlap_input(cfg, tls, other, "Den")
        pair = test_live.LiveTests.pair
        self.assertIsNone(await pair(self, b, test_live.CTX))
        await asyncio.wait_for(wb, 1)
        ra = await pair(self, a, test_live.CTX)
        self.peers[0].delta()
        self.peers[0].done()
        self.assertEqual(await self.read(ra), test_live.PCM)
        await asyncio.wait_for(wa, 1)
        self.assertIsNone(await pair(self, b, other))

    async def test_origin_change_isolates_voice_sessions(self):
        cfg, tls = self.enable()
        self.bridge.cfg.update(
            follow_device_area=True, assigned_voice_pe=True, native_assist=True
        )
        for i, room in enumerate(("Den", "Office", "Study")):
            identity = (
                test_live.CTX
                if i < 2
                else {"device_id": "a" * 32, "satellite_id": "assist_satellite.extra"}
            )
            ch = Channel()
            await ch.open(cfg, tls)
            ctx = dict(
                identity, voice_area=room, depth=0, native_assist=True, playback=True
            )
            for item in (
                Transcribe(context=ctx),
                AudioStart(16000, 2, 1),
                AudioChunk(16000, 2, 1, test_live.PCM),
                AudioStop(),
            ):
                await ch.write(item.event())
            receipt = Transcript.from_event(await ch.read())
            fake = AsyncMock(return_value={"status": "ok", "state": "idle"})
            worker = asyncio.create_task(ch.serve(receipt.text, fake))
            async with self.client() as c:
                await c.write_event(Transcript(receipt.text, context=identity).event())
                reply = Handled.from_event(await c.read_event())
            peer = self.peers[i]
            await asyncio.wait_for(peer.answer.wait(), 1)
            self.assertIn(
                '"area": "' + room + '"', peer.sent[-1]["response"]["instructions"]
            )
            peer.done([call("television", args={"action": "status"})])
            peer.delta()
            peer.done()
            self.assertEqual(await self.read(reply.text), test_live.PCM)
            await asyncio.wait_for(worker, 2)
            fake.assert_awaited_once_with(
                "television", {"action": "status", "room": "here"}
            )

    async def test_plaintext_downgrade_denied(self):
        self.enable()
        async with self.client() as c:
            await c.write_event(Transcribe(context=test_live.CTX).event())
            self.assertEqual((await c.read_event()).type, "error")
        self.assertFalse(self.peers)
