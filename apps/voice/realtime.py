"""One read-only, turn-based Wyoming satellite. No audio or transcripts logged."""

import argparse
import asyncio
import base64
import datetime
import json
import secrets
import time
from pathlib import Path

from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException
from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioChunkConverter, AudioStart, AudioStop
from wyoming.error import Error
from wyoming.event import async_read_event, async_write_event
from wyoming.handle import Handled
from wyoming.info import (
    AsrModel,
    AsrProgram,
    Attribution,
    Describe,
    HandleModel,
    HandleProgram,
    Info,
    TtsProgram,
    TtsVoice,
)
from wyoming.tts import Synthesize

MODEL = "gpt-realtime-2.1"
meta = {
    "attribution": Attribution("OpenAI", "https://openai.com"),
    "installed": True,
    "description": "Jarvis Realtime",
    "version": "1",
}


def program(cls, child, field, name):
    return cls(
        name=name,
        **meta,
        **{
            field: [
                child(
                    name="marin" if field == "voices" else MODEL,
                    languages=["en"],
                    **meta,
                )
            ]
        },
    )


info = Info(
    asr=[program(AsrProgram, AsrModel, "models", "Jarvis Input")],
    handle=[program(HandleProgram, HandleModel, "models", "Jarvis Realtime")],
    tts=[program(TtsProgram, TtsVoice, "voices", "Jarvis Voice")],
)


def safe_rooms(rooms):
    return {
        name: v["v"]
        if type(v.get("v")) in (int, float)
        and 1 <= v["v"] <= 125
        and 0 <= time.time() - v["t"] < 600
        else None
        for name, v in rooms.items()
    }


async def speak(key, audio, rooms, diagnostic=False):
    async with (
        asyncio.timeout(18),
        connect(
            "wss://api.openai.com/v1/realtime?model=" + MODEL,
            additional_headers={"Authorization": "Bearer " + key},
            proxy=None,
            open_timeout=6,
        ) as ws,
    ):

        async def send(kind, **data):
            await ws.send(json.dumps(dict(type=kind, **data)))

        async def recv():
            e = json.loads(await ws.recv())
            if e["type"] == "error":
                print(
                    "API error",
                    e["error"].get("code"),
                    e["error"].get("param"),
                    flush=True,
                )
                raise ValueError("API")
            return e

        if (await recv())["type"] != "session.created":
            raise ValueError()
        prompt = (
            "You are Jarvis, a household voice assistant. Give a brief, direct spoken answer in English in one or two sentences. You are read only. You cannot control anything, set timers, access personal information or send messages. Never claim you took an action. If unclear, ask to repeat. Ask which room if the request is ambiguous. Only use these measured room temperatures in Fahrenheit. Null means unavailable, never substitute another room or infer HVAC status. Local time: "
            + datetime.datetime.now().astimezone().isoformat()
            + " Readings: "
            + json.dumps(safe_rooms(rooms))
        )
        await send(
            "session.update",
            session={
                "type": "realtime",
                "instructions": prompt,
                "max_output_tokens": 1200,
                "audio": {
                    "input": {"turn_detection": None},
                    "output": {"voice": "marin"},
                },
            },
        )
        while (await recv())["type"] != "session.updated":
            pass
        await send("input_audio_buffer.append", audio=base64.b64encode(audio).decode())
        await send("input_audio_buffer.commit")
        await send("response.create")
        pcm = bytearray()
        while True:
            e = await recv()
            if e["type"] == "response.output_audio.delta":
                pcm.extend(base64.b64decode(e["delta"]))
            if diagnostic and e["type"] == "response.output_audio_transcript.done":
                print("Synthetic response transcript received")
            if e["type"] == "response.done":
                if not pcm or e["response"]["status"] != "completed":
                    print(
                        "response",
                        e["response"]["status"],
                        (e["response"].get("status_details") or {}).get("reason"),
                        (
                            (e["response"].get("status_details") or {}).get("error")
                            or {}
                        ).get("code"),
                        flush=True,
                    )
                    raise ValueError()
                return bytes(pcm)


class Bridge:
    def __init__(self, config, key):
        self.cfg = config
        self.key = key
        self.rooms = {}
        self.pending = {}
        self.calls = []
        self.active = False

    def stash(self, kind, audio):
        if len(self.pending) >= 5:
            raise ValueError()
        token = kind + secrets.token_hex(16)
        self.pending[token] = audio
        asyncio.get_running_loop().call_later(40, self.pending.pop, token, None)
        return token

    async def handle(self, reader, writer):
        async def write(event):
            await async_write_event(event.event(), writer)

        try:
            if writer.get_extra_info("peername")[0] != self.cfg["ha"]:
                return
            async with asyncio.timeout(45):
                chunks = bytearray()
                converter = AudioChunkConverter(rate=24000, width=2, channels=1)
                while (event := await async_read_event(reader)) is not None:
                    if Describe.is_type(event.type):
                        return await write(info)
                    if Transcribe.is_type(event.type) or AudioStart.is_type(event.type):
                        continue
                    if AudioChunk.is_type(event.type):
                        chunk = AudioChunk.from_event(event)
                        if (chunk.rate, chunk.width, chunk.channels) != (16000, 2, 1):
                            raise ValueError()
                        chunks.extend(converter.convert(chunk).audio)
                        if len(chunks) > 48000 * 20:
                            raise ValueError()
                    elif AudioStop.is_type(event.type):
                        if len(chunks) < 4800:
                            raise ValueError()
                        return await write(
                            Transcript(self.stash("turn", bytes(chunks)))
                        )
                    elif Transcript.is_type(event.type):
                        request = Transcript.from_event(event)
                        ctx = request.context or {}
                        if ctx.get("device_id") != self.cfg[
                            "device"
                        ] or not request.text.startswith("turn"):
                            print("ignored: unpaired request", flush=True)
                            return await write(Handled(text="Use the paired speaker."))
                        audio = self.pending.pop(request.text)
                        now = time.monotonic()
                        self.calls = [t for t in self.calls if now - t < 3600]
                        if self.active or len(self.calls) >= 30:
                            raise ValueError()
                        self.active = True
                        self.calls.append(now)
                        try:
                            pcm = await speak(self.key, audio, self.rooms)
                        finally:
                            self.active = False
                        print(
                            "reply ready", round(time.monotonic() - now, 2), flush=True
                        )
                        return await write(
                            Handled(
                                text=self.stash("reply", pcm),
                                continue_conversation=False,
                            )
                        )
                    elif Synthesize.is_type(event.type):
                        token = Synthesize.from_event(event).text.strip()
                        if not token.startswith("reply"):
                            raise ValueError()
                        pcm = self.pending.pop(token)
                        await write(AudioStart(24000, 2, 1))
                        for i in range(0, len(pcm), 8192):
                            await write(AudioChunk(24000, 2, 1, pcm[i : i + 8192]))
                        await write(AudioStop())
                        print("audio delivered", flush=True)
                        return
                    else:
                        raise ValueError()
        except (
            ValueError,
            KeyError,
            TypeError,
            OSError,
            WebSocketException,
            EOFError,
        ) as e:
            print("bridge", type(e).__name__, flush=True)
            try:
                await write(Error(text="Voice trial unavailable", code="unavailable"))
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                print("client disconnected", flush=True)
        finally:
            writer.close()

    async def refresh(self):
        while True:
            try:
                proc = await asyncio.create_subprocess_exec(
                    "/usr/bin/python3", "-I", self.cfg["reader"], stdout=-1, stderr=-3
                )
                raw, _ = await proc.communicate()
                data = json.loads(raw)
                safe_rooms(data)
                self.rooms = data
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                print("sensor fetch unavailable", flush=True)
            await asyncio.sleep(150)


async def main():
    p = argparse.ArgumentParser()
    p.add_argument("config")
    p.add_argument("--test-wav")
    args = p.parse_args()
    cfg = json.loads(Path(args.config).read_text())
    key = Path(".env.local").read_text().strip().split("=", 1)[1].strip('"')
    if args.test_wav:
        import wave

        with wave.open(args.test_wav) as f:
            assert (f.getframerate(), f.getnchannels(), f.getsampwidth()) == (
                24000,
                1,
                2,
            )
            pcm = await speak(
                key,
                f.readframes(240000),
                {"Demo Studio": {"v": 71, "t": time.time()}},
                True,
            )
            print(len(pcm) / 48000, "seconds")
        return
    b = Bridge(cfg, key)
    server = await asyncio.start_server(b.handle, cfg["bind"], cfg["port"])
    print("ready", flush=True)
    async with server:
        await asyncio.gather(server.serve_forever(), b.refresh())


if __name__ == "__main__":
    asyncio.run(main())
