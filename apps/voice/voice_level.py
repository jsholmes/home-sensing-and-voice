"""Level the bridge's 24 kHz mono PCM16 answer stream."""

import sys
from array import array

# Use the next 5 ms to turn down *before* a loud transient. Leave ~4 dB
# for reconstruction between samples. Recover 0.5 dB per block after a peak.
_BLOCK = 120
_CEILING = 20800
# Dense vowels can sound much louder than a brief peak of the same height.
# Also cap the mean absolute sample amplitude in each block (~-13 dBFS).
_MEAN = 7400
_RELEASE = 10 ** (0.5 / 20)


def checked_gain(value: float) -> float:
    if type(value) not in (int, float) or not 0 <= value <= 18:
        raise ValueError("Invalid voice gain")
    return float(value)


class SpeechLevel:
    """One instance per answer. The default path passes every chunk untouched."""

    def __init__(self, gain_db: float):
        self.maximum = 10 ** (checked_gain(gain_db) / 20)
        self.gain = self.maximum
        self.pending = array("h")

    def _limit(self, block: array) -> float:
        peak = max(-min(block), max(block))
        magnitude = sum(map(abs, block))
        return min(
            self.maximum,
            _CEILING / max(1, peak),
            _MEAN * len(block) / max(1, magnitude),
        )

    def process(self, pcm: bytes, *, final: bool = False) -> bytes:
        if self.maximum == 1:
            return pcm
        samples = array("h", pcm)
        if sys.byteorder == "big":
            samples.byteswap()
        data = self.pending
        data.extend(samples)
        output = array("h")
        index = 0
        limit = None
        while index < len(data) and (final or len(data) - index >= 2 * _BLOCK):
            block = data[index : index + _BLOCK]
            index += len(block)
            ahead = data[index : index + _BLOCK]
            if limit is None:
                limit = self._limit(block)
            following = self._limit(ahead) if ahead else limit
            start = min(self.gain, limit)
            end = min(limit, following, start * _RELEASE)
            step = (end - start) / len(block)
            output.extend(
                round(sample * (start + step * i)) for i, sample in enumerate(block)
            )
            self.gain = end
            limit = following
        self.pending = data[index:]
        if sys.byteorder == "big":
            output.byteswap()
        return output.tobytes()
