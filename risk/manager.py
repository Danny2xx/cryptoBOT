"""Risk manager (E4-US2, E4-US4): every order clears these checks before any venue.

Checks, in order:
    * kill switch active -> reject everything
    * position size  - per strategy/pair, as a fraction of that strategy's equity
    * total exposure - aggregate, as a fraction of aggregate equity
    * capital cap    - hard ceiling on QUOTE deployed across all strategies
    * max drawdown   - aggregate equity vs. peak; a breach also trips the kill switch
    * daily loss     - aggregate equity vs. start of day; blocks new buys
    * cash and no-shorting
Resting (unfilled) orders count as if filled, so a grid of limit orders cannot
sneak past the limits one order at a time.

Default parameters are placeholders: Epic 4 needs Bishal's risk parameters and the
sponsor-approved capital cap before anything goes live.
"""

from dataclasses import dataclass
from typing import Any

from engine.portfolio import Portfolio
from execution.orders import Order, Side
from risk.kill_switch import KillSwitch


@dataclass(frozen=True)
class RiskLimits:
    capital_cap: float = 100.0  # QUOTE units deployed, all strategies (E4-US2)
    max_position_pct: float = 1.0  # of the strategy's own equity, per pair
    max_total_exposure_pct: float = 1.0  # of aggregate equity
    max_order_notional: float | None = None
    max_drawdown_pct: float = 0.20  # trips the kill switch
    daily_loss_pct: float = 0.05  # blocks new buys for the rest of the day
    cash_buffer_pct: float = 0.02  # headroom for slippage, fees and gas

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "RiskLimits":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


class RiskManager:
    def __init__(self, limits: RiskLimits, kill_switch: KillSwitch):
        self.limits = limits
        self.kill = kill_switch

    def breach(self, portfolio: Portfolio) -> str | None:
        """Portfolio-level breach that must halt trading, or None."""
        dd = portfolio.drawdown()
        if dd >= self.limits.max_drawdown_pct:
            cap = self.limits.max_drawdown_pct
            return f"max drawdown breached ({dd:.2%} >= {cap:.2%})"
        return None

    def check(
        self,
        order: Order,
        price: float,
        portfolio: Portfolio,
        open_orders: list[Order],
    ) -> list[str]:
        """Reasons the order must be rejected. Empty list = approved."""
        lim = self.limits
        if self.kill.active():
            return [f"kill switch active: {self.kill.reason()}"]
        if order.qty <= 0:
            return ["order quantity must be positive"]
        book = portfolio.books.get(order.strategy)
        if book is None:
            return [f"no capital allocated to strategy {order.strategy!r}"]

        px = order.limit_price or price
        notional = order.qty * px
        mine = [
            o
            for o in open_orders
            if o.strategy == order.strategy and o.pair == order.pair
        ]
        reasons = []
        if lim.max_order_notional is not None and notional > lim.max_order_notional:
            reasons.append(
                f"order notional {notional:.2f} > max {lim.max_order_notional:.2f}"
            )

        if order.side == Side.SELL:
            reserved = sum(o.qty for o in mine if o.side == Side.SELL)
            if order.qty > book.position(order.pair) - reserved + 1e-9:
                reasons.append("sell exceeds held position (no shorting)")
            return reasons

        # BUY checks
        pending_buys = [o for o in open_orders if o.side == Side.BUY]
        my_pending = sum(
            o.qty * (o.limit_price or price) for o in mine if o.side == Side.BUY
        )
        all_pending = sum(o.qty * (o.limit_price or price) for o in pending_buys)

        need = (notional + my_pending) * (1 + lim.cash_buffer_pct)
        if need > book.cash:
            reasons.append(f"insufficient cash: need {need:.2f}, have {book.cash:.2f}")

        pos_after = book.position(order.pair) * price + my_pending + notional
        pos_cap = lim.max_position_pct * book.equity()
        if pos_after > pos_cap + 1e-9:
            reasons.append(f"position {pos_after:.2f} > limit {pos_cap:.2f}")

        exposure_after = portfolio.exposure() + all_pending + notional
        if exposure_after > lim.capital_cap + 1e-9:
            reasons.append(
                f"capital cap: deployed would be {exposure_after:.2f} "
                f"> cap {lim.capital_cap:.2f}"
            )
        exp_cap = lim.max_total_exposure_pct * portfolio.equity()
        if exposure_after > exp_cap + 1e-9:
            reasons.append(f"total exposure {exposure_after:.2f} > limit {exp_cap:.2f}")

        dd = portfolio.drawdown()
        if dd >= lim.max_drawdown_pct:
            reasons.append(f"max drawdown breached ({dd:.2%})")
        day = portfolio.daily_change()
        if day <= -lim.daily_loss_pct:
            reasons.append(f"daily loss limit hit ({day:.2%})")
        return reasons
