"""Exercise the three Wyoming stages with synthetic silence and a fake provider."""
import asyncio
from unittest.mock import patch

from wyoming.asr import Transcript, Transcribe
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.client import AsyncTcpClient
from wyoming.handle import Handled
from wyoming.tts import Synthesize

from realtime import Bridge


async def main():
    host = "127.0.0.1"
    bridge = Bridge({"ha": host, "device": "demo"}, "unused")
    server = await asyncio.start_server(bridge.handle, host, 0)
    port = server.sockets[0].getsockname()[1]

    def client():
        return AsyncTcpClient(host, port, read_timeout=3)

    async with server, client() as stt:
        await stt.write_event(Transcribe(language="en").event())
        await stt.write_event(AudioStart(16000, 2, 1).event())
        await stt.write_event(AudioChunk(16000, 2, 1, bytes(16000)).event())
        await stt.write_event(AudioStop().event())
        ref = Transcript.from_event(await stt.read_event()).text
        with patch("realtime.speak", return_value=bytes(24000)) as provider:
            async with client() as agent:
                await agent.write_event(Transcript(ref, context={"device_id": "demo"}).event())
                reply = Handled.from_event(await agent.read_event()).text
            provider.assert_awaited_once()
        async with client() as tts:
            await tts.write_event(Synthesize(text=reply).event())
            received = 0
            while True:
                event = await tts.read_event()
                if AudioStop.is_type(event.type):
                    break
                if AudioChunk.is_type(event.type):
                    received += len(AudioChunk.from_event(event).audio)
                elif not AudioStart.is_type(event.type):
                    raise RuntimeError("Unexpected playback event")
            if received != 24000 or bridge.pending:
                raise RuntimeError("Incomplete turn")
            print("Synthetic round trip passed (24,000 bytes, no cloud or hardware).")


if __name__ == "__main__":
    asyncio.run(main())
