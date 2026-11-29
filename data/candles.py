"""Aggregate live ticks into fixed-interval candles.

Strategies are designed and backtested on candles (e.g. hourly or daily), so the
live runner turns its frequent pool reads into candles of the same interval. The
engine only sees *completed* candles, exactly like the backtester.
"""

from dataclasses import replace
from datetime import datetime, timezone

from data.market_state import MarketState


class CandleAggregator:
    def __init__(self, bar_seconds: int):
        if bar_seconds <= 0:
            raise ValueError("bar_seconds must be positive")
        self.bar = bar_seconds
        self.current: dict[str, MarketState] = {}
        self.bucket: dict[str, int] = {}

    def _bucket(self, ts: datetime) -> int:
        return int(ts.timestamp()) // self.bar

    def add(self, tick: MarketState) -> MarketState | None:
        """Feed a tick; returns the previous candle when this tick starts a new one."""
        b = self._bucket(tick.timestamp)
        cur = self.current.get(tick.pair)
        if cur is None or self.bucket[tick.pair] != b:
            done = cur
            self.bucket[tick.pair] = b
            start = datetime.fromtimestamp(b * self.bar, timezone.utc)
            self.current[tick.pair] = replace(
                tick,
                timestamp=start,
                open=tick.price,
                high=tick.price,
                low=tick.price,
            )
            return done
        self.current[tick.pair] = replace(
            cur,
            price=tick.price,
            high=max(cur.high or tick.price, tick.price),
            low=min(cur.low or tick.price, tick.price),
            liquidity=tick.liquidity,
            extra=tick.extra,
        )
        return None
