import time
from collections import deque

WINDOW_S = 15.0
STEP_S = 0.5


class SpeedMeter:
    def __init__(self) -> None:
        self._samples: deque[tuple[float, int]] = deque(maxlen=64)

    def reset(self) -> None:
        self._samples.clear()

    def add(self, total: int) -> None:
        now = time.monotonic()
        if self._samples and total < self._samples[-1][1]:
            self._samples.clear()
        if not self._samples or now - self._samples[-1][0] >= STEP_S:
            self._samples.append((now, total))

    def rate(self, total: int) -> float:
        now = time.monotonic()
        while len(self._samples) > 1 and now - self._samples[0][0] > WINDOW_S:
            self._samples.popleft()
        if not self._samples:
            return 0.0
        began, start = self._samples[0]
        return max(0.0, (total - start) / (now - began)) if now - began >= STEP_S else 0.0
