"""Optional local speech evidence for a paired follow-up, before any upload.

This is not a transcript, identity check or command parser. Input is signed
little-endian 16 kHz mono PCM, bounded by the bridge's existing capture limit.
"""

import hashlib
import math
import stat
import struct
from pathlib import Path

# Published silero-vad 6.2.1, silero_vad/data/silero_vad.onnx. Never fetch weights
# or unpickle an object in the bridge. Instantiate from the exact bytes checked.
MODEL_SHA256 = "1a153a22f4509e292a94e67d6f9b85e8deb25b4988682b7e174c65279d8788e3"
BLOCK = 512 * 2


def load_detector(path):
    model = Path(path)
    if (
        not model.is_absolute()
        or model.resolve() != model
        or not model.is_file()
        or model.stat().st_mode & (stat.S_IWGRP | stat.S_IWOTH)
        or model.stat().st_size > 8_000_000
    ):
        raise ValueError("Invalid speech model")
    raw = model.read_bytes()
    if hashlib.sha256(raw).hexdigest() != MODEL_SHA256:
        raise ValueError("Unexpected speech model")

    import numpy as np
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(
        raw, sess_options=options, providers=["CPUExecutionProvider"]
    )
    rate = np.array(16000, dtype=np.int64)

    def scorer():
        # Keep recurrent state and the 64-sample lookback inside one pass.
        state = np.zeros((2, 1, 128), dtype=np.float32)
        buf = np.zeros((1, 576), dtype=np.float32)

        def score(frame, gain):
            nonlocal state
            buf[:, :64] = buf[:, -64:].copy()
            buf[:, 64:] = np.frombuffer(frame, dtype="<i2").astype(np.float32) * (
                gain / 32768
            )
            try:
                probability, state = session.run(
                    None, {"input": buf, "state": state, "sr": rate}
                )
            except Exception as error:
                # Different runtime builds expose distinct native exception types.
                raise RuntimeError("Local speech inference failed") from error
            return float(probability.item())

        return score

    # A deployment problem should surface at startup, before a real turn.
    if not 0 <= scorer()(bytes(BLOCK), 1.0) <= 1:
        raise ValueError("Speech detector self-check failed")
    return lambda: SpeechGate(scorer)


class SpeechGate:
    """Release audio promptly on speech, including sustained weaker evidence."""

    def __init__(self, factory):
        self.factory = factory
        self.score = factory()
        self.samples = bytearray()
        self.offset = 0
        self.consecutive = 0
        self.detected = False
        self.failed = False

    def _check(self, frame, gain):
        p = self.score(frame, gain)
        if not math.isfinite(p) or not 0 <= p <= 1:
            raise ValueError("Invalid speech score")
        self.consecutive = self.consecutive + 1 if p >= 0.25 else 0
        # A single confident frame or three adjacent weaker ones (96 ms).
        # Avoid a minimum utterance length that would discard short replies.
        return p >= 0.5 or self.consecutive >= 3

    def _advance(self, *, last=False, gain=1.0):
        while self.offset < len(self.samples):
            end = self.offset + BLOCK
            if end > len(self.samples) and not last:
                break
            frame = bytes(self.samples[self.offset : end]).ljust(BLOCK, b"\0")
            self.offset = end
            if self._check(frame, gain):
                self.detected = True
                break
        return self.detected

    def feed(self, pcm):
        if not self.detected:
            self.samples.extend(pcm)
            try:
                return self._advance()
            except (RuntimeError, ValueError, ArithmeticError, TypeError):
                # Keep the existing relevance gate on a runtime inference error.
                self.failed = self.detected = True
        return True

    def finish(self):
        """Only weak, quiet clips need a second pass. Do not alter uploaded audio."""
        try:
            if self._advance(last=True):
                return True
            peak = max(
                (abs(x) for (x,) in struct.iter_unpack("<h", self.samples)), default=0
            )
            if 0 < peak < 4096:
                self.score = self.factory()
                self.consecutive = self.offset = 0
                return self._advance(last=True, gain=min(32.0, 8192.0 / peak))
            return False
        except (RuntimeError, ValueError, ArithmeticError, TypeError, struct.error):
            self.failed = self.detected = True
            return True
        finally:
            self.samples.clear()
