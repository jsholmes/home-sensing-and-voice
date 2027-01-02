"""Opt-in progressive Wyoming bridge. One independent conversation per authenticated satellite."""

import argparse
import asyncio
import copy
import json
import re
import secrets
import time
from contextlib import suppress
from pathlib import Path

from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioChunkConverter, AudioStart, AudioStop
from wyoming.error import Error
from wyoming.event import Event, async_read_event, async_write_event
from wyoming.handle import Handled
from wyoming.info import Describe
from wyoming.tts import (
    Synthesize,
    SynthesizeChunk,
    SynthesizeStart,
    SynthesizeStop,
    SynthesizeStopped,
)

if __package__:
    from . import effect_review
    from .fast_control import remember
    from .room_skills import Learning, preference_server
    from .diagnostics import Dialog, Journal, complete_input, timestamp
    from .live_session import (
        ASR,
        RealtimeSession,
        context_rooms,
        generate,
        paired_snapshot,
        upload,
    )
    from .live_tools import Tools, server_context
    from .music_catalog import Catalog
    from .realtime import CUE, MODEL, Bridge, info
    from .public_lookup import PublicLookup
    from .video_catalog import VideoCatalog
    from .voice_level import SpeechLevel, checked_gain
else:
    import effect_review
    from fast_control import remember
    from room_skills import Learning, preference_server
    from diagnostics import Dialog, Journal, complete_input, timestamp
    from live_session import (
        ASR,
        RealtimeSession,
        context_rooms,
        generate,
        paired_snapshot,
        upload,
    )
    from live_tools import Tools, server_context
    from music_catalog import Catalog
    from realtime import CUE, MODEL, Bridge, info
    from public_lookup import PublicLookup
    from video_catalog import VideoCatalog
    from voice_level import SpeechLevel, checked_gain

LIVE_INFO = copy.deepcopy(info)
LIVE_INFO.tts[0].supports_synthesize_streaming = True
CAPTURE_LIMIT = 16000 * 2 * 20
CLAIM_TIMEOUT = 8
PROVIDER_TIMEOUT = 18
FIRST_AUDIO_TIMEOUT = 22  # Adapter serves tools for 26 seconds from end of input.


class Turn:
    """Per-request, in-memory queues. No speech goes into the timing log."""

    def __init__(self, sequence: int, early: bool, enabled: bool):
        self.sequence = sequence
        self.early = early
        self.source = None
        self.enabled = enabled
        self.input_ref = "turn" + secrets.token_hex(16)
        self.reply_ref = "reply" + secrets.token_hex(16)
        self.paired = asyncio.Event()
        self.readings: dict = {}
        self.claimed = False
        self.ended = False
        self.start = time.monotonic()
        self.times: dict[str, float] = {}
        self.reused = False
        self.failure: str | None = None
        self.incoming: asyncio.Queue[bytes | None] = asyncio.Queue(2200)
        self.outgoing: asyncio.Queue[bytes | None] = asyncio.Queue(128)
        self.worker: asyncio.Task | None = None
        self.expiry: asyncio.TimerHandle | None = None
        self.result = False
        self.tools: Tools | None = None
        self.listen_again = False
        self.rolling = False
        self.ignored = False
        self.finished = asyncio.Event()
        self.playable = asyncio.Event()
        self.trace = None
        self.backup = bytearray()
        self.capture = None

    async def offer(self, audio: bytes):
        # Called serially with tool use on the same socket. Never arm while
        # the follow-up is still undecided, or after a playback suppression.
        if self.rolling and self.listen_again and not self.playable.is_set():
            self.listen_again = await self.tools.arm()
            self.mark("armed" if self.listen_again else "suppressed")
        await self.outgoing.put(audio)
        self.playable.set()

    def mark(self, name: str) -> None:
        self.times.setdefault(name, time.monotonic())

    async def frames(self):
        while (frame := await self.incoming.get()) is not None:
            yield frame

    def report(self, result: str) -> None:
        if self.result:
            return
        self.result = True
        if not self.enabled:
            return
        zero = self.times.get("input_end", self.start)
        print(
            json.dumps(
                dict(
                    type="bridge_timing",
                    logged_at=timestamp(),
                    sequence=self.sequence,
                    result=result,
                    path="stream" if self.early else "paired_buffer",
                    reused=self.reused,
                    failure=self.failure,
                    ms={k: round(1000 * (v - zero), 2) for k, v in self.times.items()},
                )
            ),
            flush=True,
        )


class DeviceSession:
    """Never share a live model socket, video choices or history between microphones."""

    def __init__(self, cfg, key, journal):
        recover = cfg.get("recover_context") is True
        idle = cfg.get("idle_seconds", 600)
        self.dialog = Dialog(idle, journal, recover) if journal or recover else None
        self.provider = RealtimeSession(
            key,
            idle,
            transcribe=self.dialog is not None,
            voice=cfg.get("voice", "marin"),
            voice_style=cfg.get("voice_style", "default"),
        )
        self.video = VideoCatalog.configured(key, cfg)
        self.current: Turn | None = None
        self.last_origin = None

    def reset(self):
        self.provider.discard()
        if self.dialog:
            self.dialog.reset()


class LiveBridge(Bridge):
    def __init__(self, cfg, key):
        super().__init__(cfg, key)
        if not all(
            isinstance(cfg.get(i), str) and cfg[i]
            for i in ("device", "satellite", "ha")
        ):
            raise ValueError("Need one device, satellite and HA host")
        record_audio = cfg.get("record_audio") is True
        if (record_audio or cfg.get("transcript_archive")) and (
            not cfg.get("paired_tls") or not cfg.get("transcript_dir")
        ):
            raise ValueError(
                "Recording or permanent history requires paired TLS and a private journal"
            )
        self.journal = (
            Journal(
                cfg["transcript_dir"],
                hours=cfg.get("trace_hours", 24),
                archive=cfg.get("transcript_archive"),
                record_audio=record_audio,
            )
            if cfg.get("transcript_dir")
            else None
        )
        self.learning = None
        if cfg.get("learning_dir"):
            if not (
                self.journal
                and cfg.get("paired_tls")
                and cfg.get("native_assist") is True
                and cfg.get("follow_device_area") is True
            ):
                raise ValueError(
                    "Learning requires a journal and verified, room-aware HA pairing"
                )
            try:
                self.learning = Learning(cfg["learning_dir"])
            except Exception as exc:
                print("Learning storage unavailable", type(exc).__name__, flush=True)
        if __package__:
            from .room_program import Stopwatch
        else:
            from room_program import Stopwatch
        self.effect_review = effect_review.configured(key, cfg)
        self.stopwatch = Stopwatch()
        self.public_lookup = PublicLookup.configured(key, cfg)
        self.primary = DeviceSession(cfg, key, self.journal)
        self.sessions = {cfg["device"]: self.primary}
        self.info = copy.deepcopy(LIVE_INFO)
        # Home Assistant shows the voice description in its selector.
        voice = self.info.tts[0].voices[0]
        voice.name = self.provider.voice
        voice.description = self.provider.voice.title()
        self.voice_rate = cfg.get("voice_rate", 1.0)
        if (
            type(self.voice_rate) not in (int, float)
            or not 0.9 <= self.voice_rate <= 1.1
        ):
            raise ValueError("Invalid voice rate")
        self.voice_gain_db = checked_gain(cfg.get("voice_gain_db", 0))
        self.approved = context_rooms(cfg)
        self.tls = server_context(cfg["paired_tls"]) if cfg.get("paired_tls") else None
        self.speech_gate = None
        if cfg.get("followup_vad_model"):
            if not self.tls or cfg.get("rolling_followups") is not True:
                raise ValueError("Speech detection requires paired rolling follow-ups")
            if __package__:
                from .followup_speech import load_detector
            else:
                from followup_speech import load_detector
            self.speech_gate = load_detector(cfg["followup_vad_model"])
        self.paired_readings = cfg.get("paired_room_readings") is True
        if self.paired_readings and (not self.tls or not self.approved):
            raise ValueError("Room readings require paired TLS and approved rooms")
        self.assessor = None
        if cfg.get("assessment_model"):
            if not self.journal or not self.tls:
                raise ValueError("Assessment requires paired TLS and a private journal")
            if __package__:
                from .turn_assessment import Assessor
            else:
                from turn_assessment import Assessor
            self.assessor = Assessor(key, cfg["assessment_model"])
        self.catalog = (
            Catalog(key, cfg["catalog_model"]) if cfg.get("catalog_model") else None
        )
        self.jobs: set[asyncio.Task] = set()

    @property
    def current(self):
        return self.primary.current

    @property
    def provider(self):
        return self.primary.provider

    @property
    def dialog(self):
        return self.primary.dialog

    @dialog.setter
    def dialog(self, value):
        self.primary.dialog = value

    @property
    def video(self):
        return self.primary.video

    @video.setter
    def video(self, value):
        self.primary.video = value

    def session_for(self, origin):
        device = origin[0] if origin else self.cfg["device"]
        if device in self.sessions:
            session = self.sessions.pop(device)
        else:
            if len(self.sessions) >= 16:
                # Evict only the oldest inactive secondary device. The primary
                # is also used for legacy calls and is never evicted.
                victim = next(
                    (
                        k
                        for k, v in self.sessions.items()
                        if v is not self.primary and v.current is None
                    ),
                    None,
                )
                if victim is None:
                    raise ValueError("busy")
                old = self.sessions.pop(victim)
                old.reset()
                job = asyncio.create_task(old.provider.close())
                self.jobs.add(job)
                job.add_done_callback(self.jobs.discard)
            session = DeviceSession(self.cfg, self.key, self.journal)
        self.sessions[device] = session
        if session.last_origin != origin:
            if session.current:
                raise ValueError("source changed while active")
            session.reset()
            if session.last_origin is not None:
                session.video = VideoCatalog.configured(self.key, self.cfg)
            session.last_origin = origin
        return session

    def lookup(self, token, field):
        # The Wyoming conversation and TTS stages arrive on fresh connections.
        return next(
            (
                s.current
                for s in self.sessions.values()
                if s.current and getattr(s.current, field) == token
            ),
            None,
        )

    def verified(self, ctx) -> bool:
        return (
            isinstance(ctx, dict)
            and ctx.get("device_id") == self.cfg["device"]
            and ctx.get("satellite_id") == self.cfg["satellite"]
        )

    def routed_origin(self, ctx, secure):
        # Additional sources require the mutually authenticated HA adapter.
        if not (
            secure
            and self.tls
            and self.cfg.get("follow_device_area") is True
            and isinstance(ctx, dict)
            and ctx.get("native_assist") is True
            and "voice_area" in ctx
        ):
            return None
        room = ctx["voice_area"]
        if not isinstance(room, str) or (
            room and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 '-]{0,47}", room)
        ):
            raise ValueError("invalid voice area")
        device, satellite = ctx.get("device_id"), ctx.get("satellite_id")
        if not self.verified(ctx) and not (
            self.cfg.get("assigned_voice_pe") is True
            and room
            and isinstance(device, str)
            and re.fullmatch("[a-f0-9]{32}", device)
            and isinstance(satellite, str)
            and re.fullmatch(r"assist_satellite\.[a-z0-9_]{1,200}", satellite)
        ):
            raise ValueError("unverified microphone")
        return (device, satellite, room)

    def finish(self, turn: Turn, result: str) -> None:
        if turn.session.current is not turn:
            return
        turn.session.current = None
        turn.finished.set()
        turn.backup.clear()
        turn.playable.set()
        if turn.expiry:
            turn.expiry.cancel()
        if turn.worker and not turn.worker.done():
            turn.worker.cancel()
        # Wake a consumer waiting on a cancelled producer and drop queued PCM.
        if result == "interrupted":
            while not turn.outgoing.empty():
                turn.outgoing.get_nowait()
            turn.outgoing.put_nowait(None)
        if result != "answer_written" and turn.worker:
            turn.session.provider.discard(
                cancel=turn.paired.is_set()
                and not turn.ignored
                and "validated" not in turn.times
            )
        if turn.trace:
            if "submitted" not in turn.times and not turn.trace.user_ready.is_set():
                turn.trace.input("", "not_submitted")
            turn.trace.finish(result, turn.failure, turn.times, turn.reused)
            if turn.tools and turn.tools.learning and not turn.ignored:
                prior = list(turn.session.dialog.recent)[:-1]
                job = asyncio.create_task(
                    remember(
                        turn.tools.learning, turn.trace, prior[-1] if prior else None
                    )
                )
                self.jobs.add(job)
                job.add_done_callback(self.jobs.discard)
        if turn.capture is not None:
            mic, reply = turn.capture
            turn.capture = None
            if turn.trace and turn.paired.is_set() and not turn.ignored:
                job = asyncio.create_task(self.journal.audio(turn.trace, mic, reply))
                self.jobs.add(job)
                job.add_done_callback(self.jobs.discard)
            else:
                mic.clear()
                reply.clear()
        turn.report(result)

    def expire_after(self, turn: Turn, reason: str) -> None:
        if turn.expiry:
            turn.expiry.cancel()
        turn.expiry = asyncio.get_running_loop().call_later(
            CLAIM_TIMEOUT, self.finish, turn, reason
        )

    async def close(self):
        for session in self.sessions.values():
            if session.current:
                self.finish(session.current, "aborted")
            if session.dialog:
                session.dialog.reset()
        if self.jobs:
            await asyncio.gather(*tuple(self.jobs), return_exceptions=True)
        await asyncio.gather(*(s.provider.close() for s in self.sessions.values()))
        if self.journal:
            await self.journal.close()

    def begin(self, early: bool, origin=None) -> Turn:
        session = self.session_for(origin)
        if (
            session.current
            and early
            and session.current.paired.is_set()
            and (session.current.claimed or self.cfg.get("defer_playback") is True)
        ):
            self.finish(session.current, "interrupted")
        if session.current is not None:
            raise ValueError("busy")
        now = time.monotonic()
        self.calls = [t for t in self.calls if now - t < 3600]
        self.sequence += 1
        session.current = turn = Turn(
            self.sequence, early, self.cfg.get("stage_timings") is True
        )
        turn.session = session
        turn.source = origin
        if len(self.calls) >= 30:
            turn.failure = "limited"
        return turn

    def start(self, turn: Turn) -> None:
        if turn.worker is not None or turn.failure:
            return
        # Two microphones can be waiting for speech at the quota boundary.
        now = time.monotonic()
        self.calls = [t for t in self.calls if now - t < 3600]
        if len(self.calls) >= 30:
            turn.failure = "limited"
            turn.listen_again = False
            return
        self.calls.append(now)
        turn.worker = task = asyncio.create_task(self.produce(turn))
        self.jobs.add(task)
        task.add_done_callback(self.jobs.discard)

    async def produce(self, turn: Turn) -> None:
        try:
            async with asyncio.timeout(32):
                ws, turn.reused = await turn.session.provider.borrow()
                turn.mark("session_ready")
                await upload(ws, turn.frames(), turn.mark)
                await turn.paired.wait()
            async with asyncio.timeout(PROVIDER_TIMEOUT):
                background = None
                if turn.session.dialog and turn.trace and not turn.reused:
                    background = await turn.session.dialog.background(turn.trace)
                answered = await generate(
                    ws,
                    turn.readings if self.paired_readings else self.rooms,
                    turn.offer,
                    turn.mark,
                    approved=self.approved,
                    tools=turn.tools,
                    trace=turn.trace,
                    background=background,
                    voice_style=turn.session.provider.voice_style,
                    screen_followup=turn.rolling and "followup" in turn.times,
                )
            if answered:
                if turn.tools and turn.tools.looked_on_web:
                    # Do not retain web tool results on a device-capable socket.
                    # As usual, the next turn can recover prior spoken dialogue.
                    turn.session.provider.discard()
                elif turn.tools and turn.tools.completed_locally:
                    # Discard the unsent draft and rebuild from the verified receipt next time.
                    turn.session.provider.discard(
                        cancel=turn.trace.data["learning"]["generation_started"]
                    )
                else:
                    turn.session.provider.release()
            else:
                # Throw away the entire socket, including the ignored input.
                # finish() handles the async drain and local trace.
                turn.ignored = True
                turn.listen_again = False
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Never print provider text, requests, audio or credentials.
            turn.failure = type(exc).__name__
            turn.mark("failed")
            if turn.session.current is turn:
                turn.session.provider.discard(cancel=turn.paired.is_set())
        await turn.outgoing.put(None)
        turn.playable.set()

    async def listen(
        self, transcribe: Transcribe, reader, writer, secure=False
    ) -> None:
        # Legacy STT has no device identity. Keep those frames local until
        # the conversation service verifies both IDs. Reject a mismatched claim.
        origin = self.routed_origin(transcribe.context, secure)
        if (
            transcribe.context is not None
            and not origin
            and not self.verified(transcribe.context)
        ):
            raise ValueError("wrong microphone")
        early = bool(origin) or self.verified(transcribe.context)
        if secure and not early or self.tls and not secure:
            raise ValueError("paired transport required")
        if secure:
            depth = transcribe.context.get("depth")
            if type(depth) is not int or not 0 <= depth <= 2:
                raise ValueError("invalid continuation")
        turn = self.begin(early, origin)
        try:
            gate = None
            if secure:
                ctx = transcribe.context
                if self.paired_readings:
                    turn.readings = paired_snapshot(
                        ctx.get("room_readings"), self.approved
                    )
                if (
                    self.tls
                    and self.journal
                    and self.journal.record_audio
                    and not turn.failure
                ):
                    turn.capture = (bytearray(), bytearray())
                if depth:
                    turn.mark("followup")
                turn.rolling = (
                    self.cfg.get("rolling_followups") is True
                    and self.cfg.get("followups") is True
                    and self.cfg.get("defer_playback") is True
                    and ctx.get("rolling_followups") is True
                    and ctx.get("can_listen") is True
                )
                if depth and turn.rolling and self.speech_gate and not turn.failure:
                    gate = self.speech_gate()
                turn.listen_again = (
                    ctx.get("can_listen") is True
                    and self.cfg.get("followups") is True
                    and (depth < 2 or turn.rolling)
                    and len(self.calls) < 29
                    and not turn.failure
                )
                playback = (
                    ctx.get("playback") is True and self.cfg.get("playback") is True
                )
                native = (
                    ctx.get("native_assist") is True
                    and self.cfg.get("native_assist") is True
                )
                turn.tools = Tools(
                    reader,
                    writer,
                    turn,
                    playback,
                    self.catalog,
                    native=native,
                    video=turn.session.video
                    if ctx.get("video_enabled") is True
                    else None,
                    area=origin[2] if origin else None,
                    temperature_area=ctx.get("temperature_area") if origin else None,
                )
                if (
                    origin
                    and origin[2]
                    and type(ctx.get("tv_volume_version")) is int
                    and ctx["tv_volume_version"] == 1
                ):
                    turn.tools.enable_tv_volume()
                if (
                    origin
                    and origin[2]
                    and type(ctx.get("viewing_version")) is int
                    and ctx["viewing_version"] in (1, 2, 3)
                ):
                    turn.tools.enable_viewing(
                        panel=ctx["viewing_version"] == 2,
                        startup=ctx["viewing_version"] == 3,
                    )
                if native and origin and origin[2] and self.tls:
                    turn.tools.enable_lookup(self.public_lookup)
                nearby = ctx.get("related_rooms")
                if (
                    native
                    and origin
                    and origin[2]
                    and isinstance(nearby, list)
                    and len(nearby) <= 6
                    and all(
                        isinstance(x, str)
                        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 '-]{0,47}", x)
                        and x.rsplit(" ", 1)[0].casefold()
                        == origin[2].rsplit(" ", 1)[0].casefold()
                        and x.rsplit(" ", 1)[-1].casefold()
                        in (
                            "bedroom",
                            "bathroom",
                            "bath",
                            "hallway",
                            "hall",
                            "closet",
                            "suite",
                            "bed",
                        )
                        for x in nearby
                    )
                ):
                    turn.tools.related_rooms = tuple(nearby)
                turn.tools.combined = bool(
                    native
                    and playback
                    and origin
                    and origin[2]
                    and type(ctx.get("combined_control_version")) is int
                    and ctx["combined_control_version"] == 1
                )
                if (
                    turn.tools.combined
                    and self.tls
                    and self.cfg.get("room_programs") is True
                    and type(ctx.get("room_program_version")) is int
                    and ctx["room_program_version"] == 1
                ):
                    turn.tools.enable_programs(
                        self.stopwatch,
                        media=type(ctx.get("room_media_version")) is int
                        and ctx["room_media_version"] == 1,
                    )
                    if (
                        type(ctx.get("movie_night_version")) is int
                        and ctx["movie_night_version"] == 1
                    ):
                        turn.tools.enable_movie()
                        if (
                            type(ctx.get("movie_volume_version")) is int
                            and ctx["movie_volume_version"] == 1
                        ):
                            turn.tools.enable_movie_levels()
                    if (
                        type(ctx.get("lighting_version")) is int
                        and ctx["lighting_version"] == 1
                    ):
                        turn.tools.enable_lighting()
                        if (
                            type(ctx.get("scoped_lights_version")) is int
                            and ctx["scoped_lights_version"] == 1
                        ):
                            turn.tools.enable_scoped_lights()
                        if (
                            type(ctx.get("exit_path_version")) is int
                            and ctx["exit_path_version"] == 1
                        ):
                            turn.tools.enable_exit()
                    if (
                        type(ctx.get("receiver_version")) is int
                        and ctx["receiver_version"] == 1
                    ):
                        turn.tools.enable_receiver()
                    if (
                        type(ctx.get("tv_position_version")) is int
                        and ctx["tv_position_version"] == 1
                    ):
                        turn.tools.enable_position()
                        if (
                            type(ctx.get("movie_move_version")) is int
                            and ctx["movie_move_version"] == 1
                        ):
                            turn.tools.enable_handoff()
                    if turn.tools.media_programs:
                        # Bind typed contracts after the paired adapter has advertised
                        # all optional capabilities for this specific microphone.
                        turn.tools.watch = bool(
                            type(ctx.get("watch_goal_version")) is int
                            and ctx["watch_goal_version"] == 1
                            and turn.tools.film
                            and self.effect_review
                        )
                        turn.tools.enable_effect_review(self.effect_review)
                if (
                    native
                    and origin
                    and origin[2]
                    and ctx.get("room_plan_version") == 1
                ):
                    turn.tools.learning = self.learning
                    turn.tools.allow_recall()
            converter = AudioChunkConverter(rate=24000, width=2, channels=1)
            size = 0
            started = False
            async with asyncio.timeout(24) as deadline:
                while (ev := await async_read_event(reader)) is not None:
                    if AudioStart.is_type(ev.type) and not started:
                        fmt = AudioStart.from_event(ev)
                        if (fmt.rate, fmt.width, fmt.channels) != (16000, 2, 1):
                            raise ValueError("format")
                        started = True
                        continue
                    if not started:
                        raise ValueError("no start")
                    if AudioStop.is_type(ev.type):
                        if size < 3202:
                            raise ValueError("too short")
                        turn.mark("input_end")
                        turn.ended = True
                        if gate and not gate.finish():
                            # No request, trace, ASR retry, recording or quota charge.
                            # Still complete the authenticated Wyoming exchange.
                            turn.mark("no_speech")
                            turn.ignored = True
                            turn.listen_again = False
                            turn.backup.clear()
                            turn.capture = None
                            while not turn.incoming.empty():
                                turn.incoming.get_nowait()
                        else:
                            turn.incoming.put_nowait(None)
                            if gate:
                                turn.mark(
                                    "speech_check_failed"
                                    if gate.failed
                                    else "speech_detected"
                                )
                                self.start(turn)
                        gate = None
                        self.expire_after(turn, "input_unclaimed")
                        context = (
                            {"listen_again": turn.listen_again} if secure else None
                        )
                        if turn.rolling:
                            context = {"listen_again": False, "rolling_followups": True}
                        await async_write_event(
                            Transcript(turn.input_ref, context=context).event(), writer
                        )
                        if secure:
                            # Keep the adapter's private channel open for only this turn.
                            deadline.reschedule(asyncio.get_running_loop().time() + 27)
                            await turn.finished.wait()
                        return
                    if not AudioChunk.is_type(ev.type):
                        raise ValueError("missing stop")
                    chunk = AudioChunk.from_event(ev)
                    size += len(chunk.audio)
                    if (
                        (chunk.rate, chunk.width, chunk.channels) != (16000, 2, 1)
                        or size > CAPTURE_LIMIT
                        or len(chunk.audio) % 2
                    ):
                        raise ValueError("bad audio")
                    if chunk.audio:
                        turn.mark("first_input")
                        if turn.capture is not None:
                            turn.capture[0].extend(chunk.audio)
                        if (
                            self.journal
                            and self.cfg.get("retry_transcription") is True
                            and not turn.failure
                        ):
                            turn.backup.extend(chunk.audio)
                        frame = converter.convert(chunk).audio
                        if frame:
                            turn.incoming.put_nowait(frame)
                            if gate:
                                if not gate.feed(chunk.audio):
                                    continue
                                turn.mark(
                                    "speech_check_failed"
                                    if gate.failed
                                    else "speech_detected"
                                )
                                gate = None
                            if early:
                                self.start(turn)
                raise EOFError
        except BaseException:
            self.finish(turn, "input_aborted")
            raise

    async def finish_text(self, trace, pcm, finished, prior, capabilities):
        """Finish the paired transcript without delaying playback or a new turn."""
        if pcm:
            await complete_input(trace, self.key, pcm)
        if self.assessor and capabilities:
            await finished.wait()
            if not trace.user_ready.is_set():
                with suppress(TimeoutError):
                    await asyncio.wait_for(trace.user_ready.wait(), 5)
            await self.assessor.assess(trace, prior, capabilities)

    async def pair(self, request: Transcript, writer, reader=None):
        turn = self.lookup(request.text, "input_ref")
        if (
            turn is None
            or not turn.ended
            or turn.paired.is_set()
            or request.text != turn.input_ref
            or not (
                self.verified(request.context)
                if turn.source is None
                else isinstance(request.context, dict)
                and (
                    request.context.get("device_id"),
                    request.context.get("satellite_id"),
                )
                == turn.source[:2]
            )
        ):
            if (
                turn
                and turn.ended
                and request.text == turn.input_ref
                and not turn.paired.is_set()
            ):
                self.finish(turn, "denied")
            raise ValueError("unpaired")
        turn.mark("paired")
        if turn.ignored:
            await self.end_followup(turn, writer)
            return
        if turn.session.dialog:
            turn.trace = turn.session.dialog.add(
                turn.sequence,
                turn.start,
                MODEL,
                ASR,
                followup="followup" in turn.times,
            )
            if turn.source:
                turn.trace.data["voice_area"] = turn.source[2] or "Unassigned"
            if turn.rolling and "followup" in turn.times:
                turn.trace.data["followup_decision"] = "pending"
            capabilities = None
            prior = None
            if self.assessor and turn.tools and not turn.failure:
                capabilities = self.assessor.capabilities(turn.tools)
                if turn.trace.data["followup"] and len(turn.session.dialog.recent) > 1:
                    prior = tuple(turn.session.dialog.recent)[:-1]
            if (turn.backup or capabilities) and not turn.failure:
                job = asyncio.create_task(
                    self.finish_text(
                        turn.trace, turn.backup, turn.finished, prior, capabilities
                    )
                )
                turn.backup = bytearray()
                self.jobs.add(job)
                job.add_done_callback(self.jobs.discard)
        if turn.expiry:
            turn.expiry.cancel()
        turn.paired.set()
        self.start(turn)
        # On stock satellites a response reference arms a two-second playback
        # timer. Keep HA in conversation processing until PCM or a failure cue
        # is available. The separate authenticated tool socket stays live.
        if self.cfg.get("defer_playback") is True and turn.worker and not turn.failure:
            ready = asyncio.create_task(turn.playable.wait())
            closed = asyncio.create_task(reader.read(1)) if reader else None
            waiters = [ready, closed] if closed else [ready]
            try:
                done, _ = await asyncio.wait(
                    waiters,
                    timeout=FIRST_AUDIO_TIMEOUT,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if turn.session.current is not turn or closed in done:
                    raise EOFError
                if not done:
                    turn.failure = "FirstAudioTimeout"
                    turn.mark("failed")
                    turn.worker.cancel()
                    turn.session.provider.discard(cancel=True)
                    turn.worker = None
            except BaseException:
                self.finish(turn, "aborted")
                raise
            finally:
                for waiter in waiters:
                    waiter.cancel()
                await asyncio.gather(*waiters, return_exceptions=True)
            if turn.session.current is not turn:
                raise EOFError
        if turn.ignored:
            await self.end_followup(turn, writer)
            return
        self.expire_after(turn, "reply_unclaimed")
        await async_write_event(
            Handled(
                text=turn.reply_ref,
                continue_conversation=turn.listen_again and not turn.failure,
            ).event(),
            writer,
        )
        turn.mark("reply_ready")

    async def end_followup(self, turn, writer):
        self.finish(turn, "ignored_followup")
        await async_write_event(
            Handled(text="", continue_conversation=False).event(), writer
        )

    async def play(self, token: str, streaming: bool, reader, writer) -> None:
        turn = self.lookup(token, "reply_ref")
        if (
            turn is None
            or not turn.paired.is_set()
            or turn.claimed
            or token != turn.reply_ref
        ):
            raise ValueError("unknown reply")
        turn.claimed = True
        if turn.expiry:
            turn.expiry.cancel()
        turn.mark("synthesis")
        disconnected = asyncio.create_task(reader.read(1))
        result = "aborted"
        try:
            await async_write_event(AudioStart(24000, 2, 1).event(), writer)
            # Varispeed adjusts pitch and tempo together. Keep conversion state
            # for one answer only and leave the wire format and cues unchanged.
            source_rate = round(24000 * self.voice_rate)
            convert = AudioChunkConverter(rate=24000, width=2, channels=1)
            level = SpeechLevel(self.voice_gain_db)
            sent = False
            while turn.worker is not None:
                next_frame = asyncio.create_task(turn.outgoing.get())
                try:
                    await asyncio.wait(
                        (next_frame, disconnected), return_when=asyncio.FIRST_COMPLETED
                    )
                    if disconnected.done():
                        raise EOFError
                    audio = next_frame.result()
                finally:
                    if not next_frame.done():
                        next_frame.cancel()
                if turn.session.current is not turn:
                    break
                final = audio is None
                if not final and source_rate != 24000:
                    audio = convert.convert(AudioChunk(source_rate, 2, 1, audio)).audio
                audio = level.process(audio or b"", final=final)
                for i in range(0, len(audio), 8192):
                    if turn.session.current is not turn:
                        break
                    await async_write_event(
                        AudioChunk(24000, 2, 1, audio[i : i + 8192]).event(), writer
                    )
                    if turn.capture is not None:
                        turn.capture[1].extend(audio[i : i + 8192])
                    turn.mark("first_write")
                    sent = True
                if final:
                    break
            if turn.session.current is not turn:
                result = "interrupted"
            elif turn.failure or not sent:
                await async_write_event(AudioChunk(24000, 2, 1, CUE).event(), writer)
                if turn.capture is not None:
                    turn.capture[1].extend(CUE)
                result = "partial_with_cue" if sent else "cue_written"
            else:
                result = "answer_written"
            await async_write_event(AudioStop().event(), writer)
            if streaming:
                await async_write_event(SynthesizeStopped().event(), writer)
            turn.mark("last_write")
        except BaseException:
            result = "aborted"
            raise
        finally:
            disconnected.cancel()
            self.finish(turn, result)

    async def handle(self, reader, writer):
        try:
            if writer.get_extra_info("peername")[0] != self.cfg["ha"]:
                return
            async with asyncio.timeout(55):
                ev = await async_read_event(reader)
                if ev is None:
                    return
                if ev.type == "paired-tls" and self.tls:
                    await async_write_event(Event(type="paired-ready"), writer)
                    await writer.start_tls(self.tls, ssl_handshake_timeout=3)
                    request = await async_read_event(reader)
                    if not request or not Transcribe.is_type(request.type):
                        raise ValueError("expected paired audio")
                    await self.listen(
                        Transcribe.from_event(request), reader, writer, secure=True
                    )
                elif Describe.is_type(ev.type):
                    await async_write_event(self.info.event(), writer)
                elif Transcribe.is_type(ev.type):
                    await self.listen(Transcribe.from_event(ev), reader, writer)
                elif Transcript.is_type(ev.type):
                    await self.pair(Transcript.from_event(ev), writer, reader)
                elif Synthesize.is_type(ev.type):
                    await self.play(
                        Synthesize.from_event(ev).text.strip(), False, reader, writer
                    )
                elif SynthesizeStart.is_type(ev.type):
                    parts = ""
                    token = None
                    async with asyncio.timeout(4):
                        while (msg := await async_read_event(reader)) is not None:
                            if SynthesizeChunk.is_type(msg.type):
                                parts += SynthesizeChunk.from_event(msg).text
                                if len(parts) > 100:
                                    raise ValueError("oversized reply")
                            elif Synthesize.is_type(msg.type) and token is None:
                                token = Synthesize.from_event(msg).text
                            elif SynthesizeStop.is_type(msg.type):
                                if parts and (token is None or token == parts):
                                    break
                                raise ValueError("mismatched reply")
                            else:
                                raise ValueError("invalid synthesis event")
                        else:
                            raise EOFError
                    await self.play(parts.strip(), True, reader, writer)
                else:
                    raise ValueError("unknown operation")
        except Exception as exc:
            print("bridge", type(exc).__name__, flush=True)
            with suppress(Exception):
                await async_write_event(
                    Error(text="Voice unavailable", code="unavailable").event(), writer
                )
        finally:
            writer.close()


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("config")
    cfg = json.loads(Path(parser.parse_args().config).read_text())
    if cfg.get("streaming") is not True:
        raise ValueError("Explicit streaming opt-in required")
    key = Path(".env.local").read_text().strip().split("=", 1)[1].strip('"')
    bridge = LiveBridge(cfg, key)
    if bridge.journal:
        bridge.journal.start()
    server = await asyncio.start_server(bridge.handle, cfg["bind"], cfg["port"])
    controls = None
    if bridge.learning and cfg.get("learning_socket"):
        try:
            controls = await preference_server(
                bridge.learning, cfg["learning_socket"], cfg.get("learning_editor_unit")
            )
            print("Private learning ready", flush=True)
        except (ValueError, OSError) as exc:
            # Never leave an unmanageable direct path running.
            bridge.learning = None
            print("Learning controls unavailable", type(exc).__name__, flush=True)
    try:
        async with server:
            print("ready", flush=True)
            if bridge.paired_readings:
                await server.serve_forever()
            else:
                await asyncio.gather(server.serve_forever(), bridge.refresh())
    finally:
        if controls:
            controls.close()
            await controls.wait_closed()
        await bridge.close()


if __name__ == "__main__":
    asyncio.run(main())
