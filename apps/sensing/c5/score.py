import collections
import math
import statistics as st
import struct


def decode(line):
    _, tick, power, raw = line.split()
    b = bytes.fromhex(raw.decode())
    if len(b) != 106:
        raise ValueError
    vals = [
        (x & 4095) - 4096 if x & 2048 else x & 4095
        for x in struct.unpack("<50H", b[4:-2])
    ]
    a = [math.hypot(i, j) for i, j in zip(vals[::2], vals[1::2])]
    norm = math.sqrt(sum(v * v for v in a))
    if not norm:
        raise ValueError
    return int(tick), int(power), [x / norm for x in a]


class Detector:
    def __init__(self):
        self.hist = collections.deque(maxlen=12)
        self.noise = []
        self.limit = None
        self.prev = None
        self.active = False

    def add(self, row):
        t, _p, a = row
        if self.prev is not None and (
            (t - self.prev) % 2**32 > 600000 or len(a) != len(self.hist[-1])
        ):
            self.__init__()
        self.prev = t
        self.hist.append(a)
        if len(self.hist) < 7:
            return None
        h = list(self.hist)
        # A stationary link can alternate between recurring subcarrier shapes.
        # Require two out of three recent observations to differ from every
        # older shape. Leave one sample between reference and test windows.
        score = 100 * st.median(
            min(math.dist(current, prior) for prior in h[:-4]) for current in h[-3:]
        )
        if self.limit is None:
            self.noise.append(score)
            if len(self.noise) >= 90:
                m = st.median(self.noise)
                self.limit = max(
                    1.2, 1.7 * m, m + 6 * st.median(abs(x - m) for x in self.noise)
                )
        self.active = bool(self.limit and score > self.limit)
        return score
