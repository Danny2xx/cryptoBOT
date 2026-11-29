"""Paper-trading simulator (E2-US3): realistic fills, fees and slippage, no real orders.

Fill model:
    * Market orders never fill on the event that produced them. They fill on the
      *next* event for the pair, at that event's open (or price). This removes the
      look-ahead of trading at the same close the strategy just saw.
    * Buys pay ``slippage_bps`` above, sells receive ``slippage_bps`` below, plus
      AMM price impact of roughly notional / liquidity when the event carries pool
      depth. Orders whose impact exceeds ``max_impact`` are dropped, like a swap
      that would revert on its slippage limit.
    * Limit orders rest until the event's low (buy) or high (sell) crosses the
      limit. They fill at the limit, or at the open if the market gapped through it.
      On an AMM these are conditional swaps the engine would trigger, not native
      venue orders.
    * Every fill pays ``fee_bps`` of notional plus a flat ``gas_per_tx`` in QUOTE.
"""

from dataclasses import dataclass
from typing import Any

from data.market_state import MarketState
from execution.orders import Fill, Order, Side


@dataclass
class PaperConfig:
    fee_bps: float = 30.0  # Uniswap v3 0.3% pool; use 5 for 0.05% pools
    slippage_bps: float = 5.0
    gas_per_tx: float = 0.05  # QUOTE units; L2 swap gas is cents
    max_impact: float = 0.02
    model_impact: bool = True

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "PaperConfig":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


class PaperSimulator:
    def __init__(
        self,
        config: PaperConfig | None = None,
        venue: str = "paper",
        balances: dict[str, float] | None = None,
    ):
        self.cfg = config or PaperConfig()
        self.venue = venue
        self.queued: list[Order] = []  # market orders waiting for the next event
        self.resting: list[Order] = []  # limit orders
        self._balances: dict[str, float] = dict(balances or {})
        self.dropped: list[tuple[Order, str]] = []
        self._n = 0

    # --- Executor protocol ------------------------------------------------------

    def submit(self, order: Order, state: MarketState) -> list[Fill]:
        (self.queued if order.is_market else self.resting).append(order)
        return []

    def on_market(self, state: MarketState) -> list[Fill]:
        fills: list[Fill] = []
        still_queued = []
        for o in self.queued:
            if o.pair != state.pair:
                still_queued.append(o)
                continue
            fill = self._market_fill(o, state)
            if fill:
                fills.append(fill)
        self.queued = still_queued

        still_resting = []
        for o in self.resting:
            fill = self._limit_fill(o, state) if o.pair == state.pair else None
            if fill:
                fills.append(fill)
            else:
                still_resting.append(o)
        self.resting = still_resting
        for f in fills:
            self._settle(f, state)
        return fills

    def cancel(self, client_order_id: str) -> Order | None:
        for book in (self.queued, self.resting):
            for o in book:
                if o.client_order_id == client_order_id:
                    book.remove(o)
                    return o
        return None

    def cancel_all(self) -> list[Order]:
        cancelled = self.queued + self.resting
        self.queued, self.resting = [], []
        return cancelled

    def open_orders(self) -> list[Order]:
        return self.queued + self.resting

    def balances(self) -> dict[str, float]:
        return dict(self._balances)

    # --- fill model -------------------------------------------------------------

    def _impact(self, notional: float, state: MarketState) -> float:
        if not self.cfg.model_impact or not state.liquidity:
            return 0.0
        return notional / state.liquidity

    def _costs(self, notional: float) -> tuple[float, float]:
        return notional * self.cfg.fee_bps / 10_000, self.cfg.gas_per_tx

    def _make_fill(self, o: Order, price: float, state: MarketState) -> Fill:
        self._n += 1
        fee, gas = self._costs(price * o.qty)
        return Fill(o, price, o.qty, fee, gas, state.timestamp, f"paper-{self._n}")

    def _market_fill(self, o: Order, state: MarketState) -> Fill | None:
        ref = state.open if state.open is not None else state.price
        impact = self._impact(ref * o.qty, state)
        if impact > self.cfg.max_impact:
            self.dropped.append((o, f"price impact {impact:.2%} > max"))
            return None
        slip = self.cfg.slippage_bps / 10_000 + impact
        px = ref * (1 + slip) if o.side == Side.BUY else ref * (1 - slip)
        return self._make_fill(o, px, state)

    def _limit_fill(self, o: Order, state: MarketState) -> Fill | None:
        assert o.limit_price is not None
        lim = o.limit_price
        opened = state.open if state.open is not None else state.price
        if o.side == Side.BUY:
            low = state.low if state.low is not None else state.price
            if low <= lim:
                return self._make_fill(o, min(lim, opened), state)
        else:
            high = state.high if state.high is not None else state.price
            if high >= lim:
                return self._make_fill(o, max(lim, opened), state)
        return None

    def _settle(self, f: Fill, state: MarketState) -> None:
        base, quote = state.base, state.quote
        sign = 1 if f.order.side == Side.BUY else -1
        b = self._balances
        b[base] = b.get(base, 0.0) + sign * f.qty
        b[quote] = b.get(quote, 0.0) - sign * f.notional - f.fee - f.gas
