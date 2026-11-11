"""Smoothing: median and MAD for RSSI series, a Kalman filter for positions."""

from __future__ import annotations

from collections import deque
from typing import List, Optional, Sequence, Tuple

Matrix2 = Tuple[Tuple[float, float], Tuple[float, float]]


def median(values: Sequence[float]) -> float:
    if not values:
        raise ValueError("empty sequence")
    s = sorted(values)
    mid = len(s) // 2
    if len(s) % 2:
        return float(s[mid])
    return (s[mid - 1] + s[mid]) / 2.0


def mad_sigma(values: Sequence[float]) -> float:
    """Robust standard deviation from the median absolute deviation.

    RSSI series are full of outliers (reflections, a body in the way) that
    would inflate a plain standard deviation. 1.4826 scales MAD to sigma for
    normally distributed data.
    """
    if len(values) < 2:
        return 0.0
    m = median(values)
    return 1.4826 * median([abs(v - m) for v in values])


class RssiFilter:
    """Sliding window over the latest readings of one device at one node."""

    def __init__(self, window: int = 7) -> None:
        self.window = max(1, int(window))
        self._values: deque = deque(maxlen=self.window)

    def add(self, rssi: float) -> float:
        self._values.append(float(rssi))
        return self.smoothed

    @property
    def values(self) -> List[float]:
        return list(self._values)

    @property
    def count(self) -> int:
        return len(self._values)

    @property
    def smoothed(self) -> float:
        return median(self._values)

    @property
    def sigma(self) -> float:
        """Spread in dB. Fewer than three readings give no usable estimate."""
        if len(self._values) < 3:
            return 0.0
        return mad_sigma(self._values)

    def set_window(self, window: int) -> None:
        self.window = max(1, int(window))
        self._values = deque(self._values, maxlen=self.window)

    def clear(self) -> None:
        self._values.clear()


class PositionKalman:
    """Kalman filter for a 2D position with a random-walk motion model.

    The state is just (x, y). Between two updates the covariance grows by
    (speed * dt)^2 per axis, i.e. how far the device could have moved. Each
    measurement brings its own covariance from the trilateration, so a vague
    fix barely moves the estimate and a sharp one moves it a lot, along the
    right axis. A fixed EMA factor cannot do that.
    """

    def __init__(self, speed: float = 0.7) -> None:
        self.speed = speed
        self.x: Optional[float] = None
        self.y: Optional[float] = None
        self.p: Matrix2 = ((0.0, 0.0), (0.0, 0.0))
        self.t: float = 0.0

    @property
    def ready(self) -> bool:
        return self.x is not None

    def reset(self) -> None:
        self.x = self.y = None

    def update(self, x: float, y: float, cov: Matrix2, t: float) -> Tuple[float, float, Matrix2]:
        if self.x is None or self.y is None:
            self.x, self.y, self.p, self.t = x, y, cov, t
            return x, y, cov
        dt = max(0.0, t - self.t)
        self.t = t
        q = (self.speed * dt) ** 2
        (a, b), (_, d) = self.p
        a, d = a + q, d + q
        # S = P + R, K = P S^-1
        (ra, rb), (_, rd) = cov
        sa, sb, sd = a + ra, b + rb, d + rd
        det = sa * sd - sb * sb
        if det <= 1e-12:
            return self.x, self.y, self.p
        ia, ib, id_ = sd / det, -sb / det, sa / det
        ka = a * ia + b * ib
        kb = a * ib + b * id_
        kc = b * ia + d * ib
        kd = b * ib + d * id_
        rx, ry = x - self.x, y - self.y
        self.x += ka * rx + kb * ry
        self.y += kc * rx + kd * ry
        # P = (I - K) P, kept symmetric
        na = (1 - ka) * a - kb * b
        nb = (1 - ka) * b - kb * d
        nd = -kc * b + (1 - kd) * d
        self.p = ((na, nb), (nb, nd))
        return self.x, self.y, self.p
