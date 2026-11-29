"""Order and fill types shared by strategies, risk, execution and the engine."""

from dataclasses import dataclass
from datetime import datetime
from enum import Enum


class Side(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


@dataclass(frozen=True)
class Order:
    strategy: str
    pair: str
    side: Side
    qty: float  # BASE units
    client_order_id: str
    limit_price: float | None = None  # None = market order
    reason: str = ""

    @property
    def is_market(self) -> bool:
        return self.limit_price is None


@dataclass(frozen=True)
class Fill:
    order: Order
    price: float  # effective QUOTE per BASE, after slippage / price impact
    qty: float  # BASE units actually filled
    fee: float  # QUOTE units
    gas: float  # QUOTE units (network cost)
    timestamp: datetime
    venue_order_id: str = ""

    @property
    def notional(self) -> float:
        return self.price * self.qty
