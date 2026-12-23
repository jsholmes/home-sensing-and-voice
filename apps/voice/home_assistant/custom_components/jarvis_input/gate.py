"""Fail closed unless each frame comes from the designated active run."""

import asyncio
from contextlib import contextmanager


class PairError(ValueError):
    pass


@contextmanager
def paired_frames(runtime, config, stt_id, queue_factory):
    # These are version-specific Assist internals. Never replace an existing
    # capture, and remove only our own temporary, in-memory reference queue.
    drive = runtime.pipeline_runs._pipeline_runs.get(config["pipeline_id"], {})
    if len(drive) != 1:
        raise PairError("ambiguous pipeline")
    run = next(iter(drive.values()))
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
            len(drive) != 1
            or drive.get(run.id) is not run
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
