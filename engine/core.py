"""Strategy engine (BRD §4.2): orchestration, state and lifecycle.

For each market event:
    1. kill switch tripped?  -> halt: cancel open orders, stop all strategies
    2. let the executor fill queued / resting orders at this event's prices
    3. mark the portfolio to market; drawdown breach -> trip kill switch, halt
    4. feed the event to each strategy trading that pair
    5. every order -> risk manager -> executor; fills -> book + strategy

Backtest, paper and live mode all run this same class (E3-US5); only the
executor and the event source differ.
"""

import time
from typing import Any

from data.market_state import MarketState
from engine.portfolio import Portfolio
from execution.base import Executor
from execution.orders import Fill, Order
from observability.events import Event, EventSink, NullSink
from observability.logs import new_trace
from observability.metrics import Metrics
from risk.manager import RiskManager
from strategies.base import Strategy


class Engine:
    def __init__(
        self,
        strategies: list[Strategy],
        portfolio: Portfolio,
        executor: Executor,
        risk: RiskManager,
        events: EventSink | None = None,
        metrics: Metrics | None = None,
        emit_market: bool = False,
    ):
        self.strategies = {s.name: s for s in strategies}
        missing = set(self.strategies) - set(portfolio.books)
        if missing:
            raise ValueError(f"strategies without a book: {sorted(missing)}")
        self.portfolio = portfolio
        self.executor = executor
        self.risk = risk
        self.events = events or NullSink()
        self.metrics = metrics
        self.emit_market = emit_market
        self.halted = False
        self.halt_reason = ""
        self.last_state: dict[str, MarketState] = {}
        for s in strategies:
            s.bind(portfolio.books[s.name])

    def emit(self, kind: str, **data: Any) -> None:
        self.events.emit(Event(kind, data))

    # --- main loop step -------------------------------------------------------

    def on_market_state(self, state: MarketState) -> None:
        with new_trace():
            started = time.perf_counter()
            self._step(state)
            if self.metrics:
                self.metrics.events.labels(state.pair).inc()
                self.metrics.latency.observe(time.perf_counter() - started)
                self._update_gauges()

    def _step(self, state: MarketState) -> None:
        self.last_state[state.pair] = state
        if self.emit_market:
            self.emit(
                "market_state", pair=state.pair, price=state.price, venue=state.venue
            )
        self.check_kill_switch()

        for fill in self.executor.on_market(state):
            self._apply_fill(fill)
        self.portfolio.mark(state.pair, state.price, state.timestamp.date())

        if not self.halted:
            breach = self.risk.breach(self.portfolio)
            if breach:
                self.risk.kill.trip(breach, operator="risk-manager")
                self.halt(breach)
        if self.halted:
            return

        for strat in self.strategies.values():
            if strat.pair != state.pair:
                continue
            try:
                orders = strat.receive(state) or []
            except Exception as e:  # one broken strategy must not stop the others
                self.emit("strategy_error", strategy=strat.name, error=repr(e))
                self._count_error("strategy")
                continue
            for coid in strat.drain_cancels():
                cancelled = self.executor.cancel(coid)
                if cancelled:
                    self.emit("cancel", **_order_dict(cancelled))
            for order in orders:
                self.submit(order, state, strat)

    def check_kill_switch(self) -> bool:
        if not self.halted and self.risk.kill.active():
            self.halt(self.risk.kill.reason() or "kill switch")
        return self.halted

    # --- orders ---------------------------------------------------------------

    def submit(self, order: Order, state: MarketState, strat: Strategy) -> None:
        self.emit("signal", **_order_dict(order), price=state.price)
        reasons = self.risk.check(
            order, state.price, self.portfolio, self.executor.open_orders()
        )
        if reasons:
            self.emit("risk_reject", **_order_dict(order), reasons=reasons)
            if self.metrics:
                self.metrics.rejects.labels(order.strategy).inc()
            self._notify_reject(strat, order)
            return
        try:
            fills = self.executor.submit(order, state)
        except Exception as e:
            self.emit("order_error", **_order_dict(order), error=repr(e))
            self._count_error("execution")
            self._notify_reject(strat, order)
            return
        self.emit("order", **_order_dict(order), venue=self.executor.venue)
        if self.metrics:
            self.metrics.orders.labels(order.strategy, order.side.value).inc()
        for f in fills:
            self._apply_fill(f)

    def _apply_fill(self, fill: Fill) -> None:
        book = self.portfolio.books[fill.order.strategy]
        book.apply_fill(fill)
        strat = self.strategies.get(fill.order.strategy)
        if strat:
            strat.on_fill(fill)
        self.emit(
            "fill",
            **_order_dict(fill.order),
            fill_price=fill.price,
            fill_qty=fill.qty,
            fee=fill.fee,
            gas=fill.gas,
            venue_order_id=fill.venue_order_id,
            fill_ts=fill.timestamp.isoformat(),
        )
        if self.metrics:
            self.metrics.fills.labels(fill.order.strategy, fill.order.side.value).inc()

    def _notify_reject(self, strat: Strategy, order: Order) -> None:
        hook = getattr(strat, "on_reject", None)
        if callable(hook):
            hook(order)

    # --- lifecycle --------------------------------------------------------------

    def halt(self, reason: str) -> None:
        """Stop all strategies and cancel every open order (E4-US3)."""
        if self.halted:
            return
        self.halted = True
        self.halt_reason = reason
        try:
            cancelled = self.executor.cancel_all()
        except Exception as e:
            cancelled = []
            self.emit("order_error", error=f"cancel_all failed: {e!r}")
        for o in cancelled:
            strat = self.strategies.get(o.strategy)
            if strat:
                self._notify_reject(strat, o)
        self.emit(
            "halt",
            reason=reason,
            cancelled=[o.client_order_id for o in cancelled],
            equity=self.portfolio.equity(),
        )
        if self.metrics:
            self.metrics.halted.set(1)

    def _count_error(self, component: str) -> None:
        if self.metrics:
            self.metrics.errors.labels(component).inc()

    def _update_gauges(self) -> None:
        assert self.metrics
        for name, book in self.portfolio.books.items():
            self.metrics.equity.labels(name).set(book.equity())
        self.metrics.drawdown.set(self.portfolio.drawdown())
        self.metrics.exposure.set(self.portfolio.exposure())

    def snapshot(self) -> dict[str, Any]:
        return {
            "halted": self.halted,
            "halt_reason": self.halt_reason,
            "portfolio": self.portfolio.snapshot(),
            "open_orders": [_order_dict(o) for o in self.executor.open_orders()],
            "prices": {p: s.price for p, s in self.last_state.items()},
            "strategies": {
                name: {"pair": s.pair, "type": type(s).__name__}
                for name, s in self.strategies.items()
            },
        }


def _order_dict(o: Order) -> dict[str, Any]:
    return {
        "strategy": o.strategy,
        "pair": o.pair,
        "side": o.side.value,
        "qty": o.qty,
        "limit_price": o.limit_price,
        "client_order_id": o.client_order_id,
        "reason": o.reason,
    }
