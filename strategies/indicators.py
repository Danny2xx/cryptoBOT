"""Streaming technical indicators (E3-US3). Each ``update`` takes the newest price
and returns the indicator value, or None while it is still warming up."""

from collections import deque


class SMA:
    def __init__(self, length: int):
        self.length = length
        self.window: deque[float] = deque(maxlen=length)
        self.total = 0.0

    def update(self, price: float) -> float | None:
        if len(self.window) == self.length:
            self.total -= self.window[0]
        self.window.append(price)
        self.total += price
        if len(self.window) < self.length:
            return None
        return self.total / self.length


class EMA:
    def __init__(self, length: int):
        self.length = length
        self.alpha = 2 / (length + 1)
        self.value: float | None = None
        self.count = 0
        self._seed = SMA(length)

    def update(self, price: float) -> float | None:
        self.count += 1
        if self.value is None:
            seed = self._seed.update(price)
            if seed is not None:
                self.value = seed
            return self.value
        self.value = self.alpha * price + (1 - self.alpha) * self.value
        return self.value


class RSI:
    """Wilder's RSI."""

    def __init__(self, length: int = 14):
        self.length = length
        self.prev: float | None = None
        self.gains: list[float] = []
        self.losses: list[float] = []
        self.avg_gain: float | None = None
        self.avg_loss: float | None = None

    def update(self, price: float) -> float | None:
        if self.prev is None:
            self.prev = price
            return None
        change = price - self.prev
        self.prev = price
        gain, loss = max(change, 0.0), max(-change, 0.0)
        if self.avg_gain is None or self.avg_loss is None:
            self.gains.append(gain)
            self.losses.append(loss)
            if len(self.gains) < self.length:
                return None
            self.avg_gain = sum(self.gains) / self.length
            self.avg_loss = sum(self.losses) / self.length
        else:
            n = self.length
            self.avg_gain = (self.avg_gain * (n - 1) + gain) / n
            self.avg_loss = (self.avg_loss * (n - 1) + loss) / n
        if self.avg_loss == 0:
            return 100.0
        rs = self.avg_gain / self.avg_loss
        return 100 - 100 / (1 + rs)


class Bollinger:
    """Returns (middle, upper, lower) bands."""

    def __init__(self, length: int = 20, k: float = 2.0):
        self.length = length
        self.k = k
        self.window: deque[float] = deque(maxlen=length)

    def update(self, price: float) -> tuple[float, float, float] | None:
        self.window.append(price)
        if len(self.window) < self.length:
            return None
        mid = sum(self.window) / self.length
        var = sum((p - mid) ** 2 for p in self.window) / self.length
        sd = var**0.5
        return mid, mid + self.k * sd, mid - self.k * sd
