"""Fail closed unless each frame comes from the designated active run."""

import asyncio
from contextlib import contextmanager


class PairError(ValueError):
    pass


class FirstFrame(asyncio.Queue):
    """Temporary witness shared only while different STT calls await a first frame."""

    def __init__(self, run):
        super().__init__(maxsize=1)
        self.run = run
        self.waiters = 0
        self.owner = None

    def put_nowait(self, frame):
        if not self.full():
            self.owner = asyncio.current_task()
        super().put_nowait(frame)

    def matches(self, frame):
        return (
            self.owner is asyncio.current_task()
            and self.qsize() == 1
            and self._queue[0] is frame
        )


def unique(drive, run):
    return (
        drive.get(run.id) is run
        and sum(
            r.device_id == run.device_id or r.satellite_id == run.satellite_id
            for r in drive.values()
        )
        == 1
    )


async def identify(runtime, config, stt_id, queue_factory, source):
    """HA provides no device ID to STT. Capture and yield execute in the same task.

    Register candidates before pulling audio, then match the exact first object
    in the consuming task. Never take over an external queue. No await between
    returning a match and installing paired_frames for the remaining frames.
    """
    drive = runtime.pipeline_runs._pipeline_runs.get(config["pipeline_id"], {})
    queues = runtime.device_audio_queues
    waiting = {}
    try:
        for run in drive.values():
            device = run.device_id
            if not (
                device
                and run.satellite_id
                and run.start_stage == "stt"
                and run.end_stage == "tts"
                and run.pipeline.stt_engine == stt_id
                and unique(drive, run)
            ):
                continue
            if device not in queues:
                queues[device] = queue_factory(queue=FirstFrame(run))
            witness = queues[device]
            probe = getattr(witness, "queue", None)
            if isinstance(probe, FirstFrame) and probe.run is run:
                probe.waiters += 1
                waiting[device] = witness
        async with asyncio.timeout(10):
            frame = await anext(source, None)
        if not frame:
            raise PairError("missing audio")
        matches = [
            (device, w) for device, w in waiting.items() if w.queue.matches(frame)
        ]
        if not matches:
            # An intercom invitation has its own exclusive witness and validation.
            return None, frame
        if len(matches) != 1:
            raise PairError("ambiguous first frame")
        device, witness = matches[0]
        run = witness.queue.run
        if (
            queues.get(device) is not witness
            or witness.overflow
            or not unique(drive, run)
        ):
            raise PairError("unverified source")
        del queues[device]
        return run, frame
    finally:
        for device, witness in waiting.items():
            witness.queue.waiters -= 1
            if not witness.queue.waiters and queues.get(device) is witness:
                del queues[device]


@contextmanager
def paired_frames(runtime, config, stt_id, queue_factory, selected=None):
    # These are version-specific Assist internals. Never replace an existing
    # capture, and remove only our own temporary, in-memory reference queue.
    drive = runtime.pipeline_runs._pipeline_runs.get(config["pipeline_id"], {})
    if selected is None:
        if len(drive) != 1:
            raise PairError("ambiguous pipeline")
        run = next(iter(drive.values()))
    else:
        run = selected
        if not unique(drive, run):
            raise PairError("ambiguous device")
    device = config["device_id"]
    if (
        run.device_id != device
        or run.satellite_id != config["satellite_id"]
        or run.pipeline.stt_engine != stt_id
        or run.pipeline.tts_engine != "tts.jarvis_voice"
        or run.pipeline.conversation_engine != "conversation.jarvis_realtime"
        or run.pipeline.prefer_local_intents
        or run.start_stage != "stt"
        or run.end_stage != "tts"
    ):
        raise PairError("different run")
    queues = runtime.device_audio_queues
    if device in queues:
        raise PairError("device in use")
    witness = queue_factory(queue=asyncio.Queue(maxsize=4))
    queues[device] = witness

    def check(frame):
        # Core calls run.capture_audio(chunk.audio) synchronously before it
        # yields that very object to STT. Equal bytes alone are insufficient.
        if (
            (selected is None and len(drive) != 1)
            or not unique(drive, run)
            or run.device_id != device
            or run.satellite_id != config["satellite_id"]
            or queues.get(device) is not witness
            or witness.overflow
            or witness.queue.empty()
            or witness.queue.get_nowait() is not frame
        ):
            raise PairError("unpaired frame")

    try:
        yield check
    finally:
        if queues.get(device) is witness:
            del queues[device]
