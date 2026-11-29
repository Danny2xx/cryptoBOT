"""Per-strategy books and the aggregate portfolio (positions, cash, P&L)."""

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from execution.orders import Fill, Side


@dataclass
class Book:
    """Capital allocated to one strategy. Tracks cash, positions and P&L in QUOTE."""

    strategy: str
    initial_cash: float
    cash: float = -1.0
    positions: dict[str, float] = field(default_factory=dict)
    avg_cost: dict[str, float] = field(default_factory=dict)
    last_price: dict[str, float] = field(default_factory=dict)
    realized_pnl: float = 0.0
    fees_paid: float = 0.0
    gas_paid: float = 0.0
    trades: int = 0
    closed_trade_pnls: list[float] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.cash < 0:
            self.cash = self.initial_cash

    def position(self, pair: str) -> float:
        return self.positions.get(pair, 0.0)

    def mark(self, pair: str, price: float) -> None:
        self.last_price[pair] = price

    def exposure(self) -> float:
        return sum(q * self.last_price.get(p, 0.0) for p, q in self.positions.items())

    def equity(self) -> float:
        return self.cash + self.exposure()

    def unrealized_pnl(self) -> float:
        return sum(
            q * (self.last_price.get(p, 0.0) - self.avg_cost.get(p, 0.0))
            for p, q in self.positions.items()
        )

    def apply_fill(self, fill: Fill) -> None:
        pair, qty, px = fill.order.pair, fill.qty, fill.price
        costs = fill.fee + fill.gas
        self.fees_paid += fill.fee
        self.gas_paid += fill.gas
        self.trades += 1
        held = self.position(pair)
        if fill.order.side == Side.BUY:
            new_qty = held + qty
            # Costs are folded into the average cost so round-trip P&L is net.
            self.avg_cost[pair] = (
                held * self.avg_cost.get(pair, 0.0) + qty * px + costs
            ) / new_qty
            self.positions[pair] = new_qty
            self.cash -= qty * px + costs
        else:
            pnl = qty * (px - self.avg_cost.get(pair, 0.0)) - costs
            self.realized_pnl += pnl
            self.closed_trade_pnls.append(pnl)
            self.cash += qty * px - costs
            remaining = held - qty
            if remaining <= 1e-12:
                self.positions.pop(pair, None)
                self.avg_cost.pop(pair, None)
            else:
                self.positions[pair] = remaining
        self.last_price.setdefault(pair, px)

    def snapshot(self) -> dict[str, Any]:
        return {
            "strategy": self.strategy,
            "initial_cash": self.initial_cash,
            "cash": self.cash,
            "equity": self.equity(),
            "exposure": self.exposure(),
            "positions": dict(self.positions),
            "avg_cost": dict(self.avg_cost),
            "realized_pnl": self.realized_pnl,
            "unrealized_pnl": self.unrealized_pnl(),
            "pnl": self.equity() - self.initial_cash,
            "fees_paid": self.fees_paid,
            "gas_paid": self.gas_paid,
            "trades": self.trades,
        }

    @classmethod
    def from_snapshot(cls, snap: dict[str, Any]) -> "Book":
        return cls(
            strategy=snap["strategy"],
            initial_cash=snap["initial_cash"],
            cash=snap["cash"],
            positions=dict(snap["positions"]),
            avg_cost=dict(snap["avg_cost"]),
            realized_pnl=snap["realized_pnl"],
            fees_paid=snap["fees_paid"],
            gas_paid=snap["gas_paid"],
            trades=snap["trades"],
        )


class Portfolio:
    """All strategy books plus aggregate equity, peak and daily-start tracking."""

    def __init__(self, books: dict[str, Book]):
        self.books = books
        self.peak_equity = self.equity()
        self.day: date | None = None
        self.day_start_equity = self.equity()

    def equity(self) -> float:
        return sum(b.equity() for b in self.books.values())

    def exposure(self) -> float:
        return sum(b.exposure() for b in self.books.values())

    def initial_capital(self) -> float:
        return sum(b.initial_cash for b in self.books.values())

    def positions(self) -> dict[str, float]:
        """Net BASE quantity per pair across all books."""
        total: dict[str, float] = {}
        for b in self.books.values():
            for pair, q in b.positions.items():
                total[pair] = total.get(pair, 0.0) + q
        return total

    def mark(self, pair: str, price: float, today: date) -> None:
        for b in self.books.values():
            b.mark(pair, price)
        eq = self.equity()
        if self.day != today:
            self.day = today
            self.day_start_equity = eq
        self.peak_equity = max(self.peak_equity, eq)

    def drawdown(self) -> float:
        """Fractional drop of aggregate equity from its peak (0.1 = 10% down)."""
        if self.peak_equity <= 0:
            return 0.0
        return max(0.0, 1 - self.equity() / self.peak_equity)

    def daily_change(self) -> float:
        if self.day_start_equity <= 0:
            return 0.0
        return self.equity() / self.day_start_equity - 1

    def snapshot(self) -> dict[str, Any]:
        return {
            "equity": self.equity(),
            "exposure": self.exposure(),
            "pnl": self.equity() - self.initial_capital(),
            "drawdown": self.drawdown(),
            "peak_equity": self.peak_equity,
            "daily_change": self.daily_change(),
            "books": {k: b.snapshot() for k, b in self.books.items()},
        }
