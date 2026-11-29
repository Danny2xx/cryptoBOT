"""Common strategy interface (E3-US1).

Every strategy (rule-based, TA, ML, baselines) implements ``receive``. The engine
feeds it ``MarketState`` events and routes whatever orders it returns through the
risk manager. Strategies never talk to a venue or to the risk manager directly, so
the same class runs unchanged in backtest, paper and live mode (E3-US5).

Template for a new strategy::

    class MyStrategy(Strategy):
        def receive(self, state):
            if self.position == 0 and state.price < 1000:
                return [self.buy(self.qty_for(0.5, state.price), state, "cheap")]
            return None

Register it in ``strategies/registry.py`` so config files can refer to it by name.
"""

from abc import ABC, abstractmethod
from typing import Any, Protocol

from data.market_state import MarketState
from execution.orders import Fill, Order, Side


class BookView(Protocol):
    """Read-only view of the strategy's own capital, provided by the engine."""

    cash: float

    def position(self, pair: str) -> float: ...

    def equity(self) -> float: ...


class Strategy(ABC):
    # True if the strategy needs price history before its first decision (TA, ML).
    # The live runner then replays recent candles through ``warmup`` at startup.
    needs_warmup = False

    def __init__(self, name: str, pair: str, params: dict[str, Any] | None = None):
        self.name = name
        self.pair = pair
        self.params: dict[str, Any] = dict(params or {})
        self.book: BookView | None = None
        self._seq = 0
        self._cancels: list[str] = []

    def bind(self, book: BookView) -> None:
        self.book = book

    @abstractmethod
    def receive(self, state: MarketState) -> list[Order] | None:
        """Look at the new market state; return orders to place, or None."""

    def on_fill(self, fill: Fill) -> None:  # noqa: B027 - optional hook
        """Called after one of this strategy's orders fills."""

    def warmup(self, state: MarketState) -> None:
        """Update indicators from history without trading. Orders are discarded,
        which is safe because TA/ML decisions are driven by the current position."""
        self.receive(state)

    def get_state(self) -> dict[str, Any]:
        """Anything that must survive a restart (saved by the live runner)."""
        return {}

    def set_state(self, state: dict[str, Any]) -> None:  # noqa: B027
        """Restore what ``get_state`` returned."""

    # --- helpers ---------------------------------------------------------------

    def cancel(self, client_order_id: str) -> None:
        """Ask the engine to cancel one of this strategy's open orders."""
        self._cancels.append(client_order_id)

    def drain_cancels(self) -> list[str]:
        out, self._cancels = self._cancels, []
        return out

    @property
    def position(self) -> float:
        return self.book.position(self.pair) if self.book else 0.0

    def qty_for(self, fraction_of_equity: float, price: float) -> float:
        """BASE quantity worth ``fraction_of_equity`` of this strategy's equity."""
        if not self.book or price <= 0:
            return 0.0
        return self.book.equity() * fraction_of_equity / price

    def _order(
        self,
        side: Side,
        qty: float,
        state: MarketState,
        reason: str,
        limit_price: float | None = None,
    ) -> Order:
        self._seq += 1
        stamp = f"{state.timestamp:%Y%m%dT%H%M%S}"
        coid = f"{self.name}-{stamp}-{side.value}-{self._seq}"
        return Order(self.name, self.pair, side, qty, coid, limit_price, reason)

    def buy(
        self,
        qty: float,
        state: MarketState,
        reason: str,
        limit_price: float | None = None,
    ) -> Order:
        return self._order(Side.BUY, qty, state, reason, limit_price)

    def sell(
        self,
        qty: float,
        state: MarketState,
        reason: str,
        limit_price: float | None = None,
    ) -> Order:
        return self._order(Side.SELL, qty, state, reason, limit_price)
