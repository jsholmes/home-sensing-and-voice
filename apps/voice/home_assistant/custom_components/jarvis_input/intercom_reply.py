"""Route exactly one witnessed STT-only reply per invited device, without ASR."""

import asyncio
from contextlib import contextmanager
from dataclasses import dataclass


@dataclass
class Invitation:
    device: str
    satellite: str
    witness: object
    leg: object
    allowed: object
    claimed: bool = False


class WitnessQueue(asyncio.Queue):
    def matches(self, frame):
        return self.qsize() == 1 and self._queue[0] is frame


class Replies:
    def __init__(self, runtime, pipeline_id, stt_id, queue_factory, gate):
        self.runtime, self.pipeline_id, self.stt_id = runtime, pipeline_id, stt_id
        self.queue_factory, self.gate = queue_factory, gate
        self.open = {}

    @contextmanager
    def invite(self, device, satellite, leg, allowed):
        queues = self.runtime.device_audio_queues
        if device in queues or device in self.open:
            raise ValueError("busy")
        witness = self.queue_factory(queue=WitnessQueue(maxsize=4))
        queues[device] = witness
        self.open[device] = Invitation(device, satellite, witness, leg, allowed)
        try:
            yield
        finally:
            self.open.pop(device, None)
            if queues.get(device) is witness:
                del queues[device]

    def identify(self, first, drive):
        match = [r for r in self.open.values() if r.witness.queue.matches(first)]
        if len(match) != 1 or match[0].claimed:
            raise ValueError("uninvited")
        ticket = match[0]
        runs = [r for r in drive.values() if r.device_id == ticket.device]
        if len(runs) != 1:
            raise ValueError("ambiguous")
        run = runs[0]
        if (
            run.start_stage != "stt"
            or run.end_stage != "stt"
            or run.satellite_id != ticket.satellite
            or run.pipeline.stt_engine != self.stt_id
            or run.pipeline.prefer_local_intents
            or getattr(run, "debug_recording_queue", None) is not None
        ):
            raise ValueError("wrong pipeline")
        ticket.claimed = True
        return ticket, run

    async def capture(self, stream):
        source = aiter(stream)
        async with asyncio.timeout(5):
            first = await anext(source, None)
        if not first:
            return
        runtime = self.runtime
        drive = runtime.pipeline_runs._pipeline_runs.get(self.pipeline_id, {})
        ticket, run = self.identify(first, drive)
        leg, witness = ticket.leg, ticket.witness
        debug = runtime.pipeline_debug.get(self.pipeline_id, {}).get(run.id)
        if not debug or leg.closed.is_set() or not ticket.allowed():
            return
        leg.phase = "listening"

        async def verified():
            frame = first
            while frame is not None:
                if leg.closed.is_set() or not ticket.allowed():
                    break
                if (
                    self.open.get(ticket.device) is not ticket
                    or runtime.device_audio_queues.get(ticket.device) is not witness
                    or drive.get(run.id) is not run
                    or run.end_stage != "stt"
                    or witness.overflow
                    or not witness.queue.matches(frame)
                ):
                    raise ValueError("unverified frame")
                witness.queue.get_nowait()
                yield frame
                frame = await anext(source, None)

        def speech_started():
            return any(e.type == "stt-vad-start" for e in debug.events)

        try:
            async with asyncio.timeout(16):
                async for frame in self.gate(verified(), speech_started):
                    if not leg.append(frame):
                        break
        finally:
            if not leg.closed.is_set():
                leg.phase = "replied" if leg.pcm else "quiet"
