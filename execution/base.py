"""Execution-layer contract (BRD §4.2): one interface for every venue.

The engine only talks to venues through this protocol, so the paper simulator, the
DEX executor and any future CEX adapter are interchangeable.
"""

from typing import Protocol

from data.market_state import MarketState
from execution.orders import Fill, Order


class Executor(Protocol):
    venue: str

    def submit(self, order: Order, state: MarketState) -> list[Fill]:
        """Send an order. Returns any fills that happened immediately."""
        ...

    def on_market(self, state: MarketState) -> list[Fill]:
        """New market data arrived: return fills for queued / resting orders."""
        ...

    def cancel(self, client_order_id: str) -> Order | None:
        """Cancel one open order; returns it, or None if it was not open."""
        ...

    def cancel_all(self) -> list[Order]:
        """Cancel every open order the venue allows. Returns what was cancelled."""
        ...

    def open_orders(self) -> list[Order]: ...

    def balances(self) -> dict[str, float]:
        """Asset balances as the venue sees them (used for reconciliation)."""
        ...
