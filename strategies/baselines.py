"""Benchmark strategies (E3-US6): every report compares against these."""

from data.market_state import MarketState
from execution.orders import Order
from strategies.base import Strategy


class NoOp(Strategy):
    """Never trades. Equity stays flat: the 'do nothing' benchmark."""

    def receive(self, state: MarketState) -> list[Order] | None:
        return None


class BuyAndHold(Strategy):
    """Buys once on the first event and holds.

    params: position_pct (default 0.98, leaving room for fees and gas).
    """

    def __init__(self, name, pair, params=None):
        super().__init__(name, pair, params)
        self.position_pct = float(self.params.get("position_pct", 0.98))
        self._ordered = False

    def receive(self, state: MarketState) -> list[Order] | None:
        if self._ordered or self.position > 0:
            return None
        self._ordered = True
        qty = self.qty_for(self.position_pct, state.price)
        return [self.buy(qty, state, "buy and hold")] if qty > 0 else None
