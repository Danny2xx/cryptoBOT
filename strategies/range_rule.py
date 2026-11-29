"""Rule-based range strategy (E3-US2): staged buy/sell orders around a price range.

The range [lower, upper] is split into ``levels`` equal steps. A resting limit buy
sits at each level below the current price. When the buy at level i fills, a limit
sell is placed one step higher. When that sells, the level is re-armed. Every
tranche is the same size: ``budget_pct`` of starting equity divided by ``levels``.

params:
    lower, upper   price range (QUOTE per BASE), or instead:
    width_pct      range of +/- width_pct around the first price seen (e.g. 0.2)
    levels         number of buy levels (default 5)
    budget_pct     fraction of equity the whole grid may use (default 0.5)
    stop_below     optional: sell everything if price closes below this
"""

from data.market_state import MarketState
from execution.orders import Fill, Order, Side
from strategies.base import Strategy

EMPTY, BUY_RESTING, HELD, SELL_RESTING = "empty", "buy_resting", "held", "sell_resting"


class RangeStrategy(Strategy):
    def __init__(self, name, pair, params=None):
        super().__init__(name, pair, params)
        self.levels = int(self.params.get("levels", 5))
        self.budget_pct = float(self.params.get("budget_pct", 0.5))
        self.stop_below = self.params.get("stop_below")
        self.width_pct = self.params.get("width_pct")
        self.buy_prices: list[float] = []
        self.step = 0.0
        if "lower" in self.params and "upper" in self.params:
            self._set_range(float(self.params["lower"]), float(self.params["upper"]))
        elif self.width_pct is None:
            raise ValueError("range strategy needs lower+upper or width_pct")
        self.state = [EMPTY] * self.levels
        self.tranche_qty = [0.0] * self.levels
        self.order_level: dict[str, int] = {}
        self.stopped = False
        self._tranche_notional: float | None = None

    def _set_range(self, lower: float, upper: float) -> None:
        if not 0 < lower < upper:
            raise ValueError("range strategy needs 0 < lower < upper")
        self.lower, self.upper = lower, upper
        self.step = (upper - lower) / self.levels
        self.buy_prices = [lower + i * self.step for i in range(self.levels)]

    def receive(self, state: MarketState) -> list[Order] | None:
        if self.stopped:
            return None
        if not self.buy_prices:
            w = float(self.width_pct or 0)
            self._set_range(state.price * (1 - w), state.price * (1 + w))
        if self._tranche_notional is None and self.book:
            self._tranche_notional = self.book.equity() * self.budget_pct / self.levels
        if self.stop_below is not None and state.price < float(self.stop_below):
            self.stopped = True
            for coid in list(self.order_level):
                self.cancel(coid)
            self.order_level.clear()
            if self.position > 0:
                return [self.sell(self.position, state, "range stop-loss")]
            return None

        orders: list[Order] = []
        for i, buy_px in enumerate(self.buy_prices):
            if self.state[i] == EMPTY and buy_px < state.price:
                qty = (self._tranche_notional or 0.0) / buy_px
                if qty > 0:
                    o = self.buy(qty, state, f"range level {i} buy", limit_price=buy_px)
                    self._track(o, i, BUY_RESTING)
                    orders.append(o)
            elif self.state[i] == HELD:
                sell_px = buy_px + self.step
                qty = self.tranche_qty[i]
                o = self.sell(qty, state, f"range level {i} sell", limit_price=sell_px)
                self._track(o, i, SELL_RESTING)
                orders.append(o)
        return orders or None

    def _track(self, order: Order, level: int, new_state: str) -> None:
        self.order_level[order.client_order_id] = level
        self.state[level] = new_state

    def on_fill(self, fill: Fill) -> None:
        level = self.order_level.pop(fill.order.client_order_id, None)
        if level is None:
            return
        if fill.order.side == Side.BUY:
            self.state[level] = HELD
            self.tranche_qty[level] = fill.qty
        else:
            self.state[level] = EMPTY
            self.tranche_qty[level] = 0.0

    def get_state(self) -> dict:
        # After a restart nothing is resting any more (the engine/simulator queue is
        # in memory), so resting buys re-arm and resting sells go back to held.
        restored = [
            EMPTY if s == BUY_RESTING else HELD if s == SELL_RESTING else s
            for s in self.state
        ]
        return {
            "lower": getattr(self, "lower", None),
            "upper": getattr(self, "upper", None),
            "state": restored,
            "tranche_qty": self.tranche_qty,
            "tranche_notional": self._tranche_notional,
            "stopped": self.stopped,
        }

    def set_state(self, state: dict) -> None:
        if state.get("lower") is not None:
            self._set_range(state["lower"], state["upper"])
        if len(state.get("state", [])) == self.levels:
            self.state = list(state["state"])
            self.tranche_qty = list(state["tranche_qty"])
        self._tranche_notional = state.get("tranche_notional")
        self.stopped = bool(state.get("stopped", False))

    def on_reject(self, order: Order) -> None:
        """Engine callback when risk rejects one of our orders: re-arm the level."""
        level = self.order_level.pop(order.client_order_id, None)
        if level is not None:
            self.state[level] = EMPTY if order.side == Side.BUY else HELD
