"""The common market-data event every feed is normalized into (E2-US1).

Strategies, the engine, the paper simulator and the backtester all consume this one
type, so a strategy cannot tell whether it is running on replayed history or on a
live DEX pool.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class MarketState:
    venue: str
    pair: str  # "BASE/QUOTE", e.g. "WETH/USDC"; price is QUOTE per 1 BASE
    timestamp: datetime  # timezone-aware UTC
    price: float  # last / mid / candle close
    open: float | None = None
    high: float | None = None
    low: float | None = None
    volume: float | None = None
    # Approximate depth in QUOTE units (e.g. the pool's quote-token reserve). Used by
    # the paper simulator to model AMM price impact. None = ignore price impact.
    liquidity: float | None = None
    source: str = ""
    extra: dict[str, Any] = field(default_factory=dict, compare=False)

    @property
    def base(self) -> str:
        return self.pair.split("/")[0]

    @property
    def quote(self) -> str:
        return self.pair.split("/")[1]
