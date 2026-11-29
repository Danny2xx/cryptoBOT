"""Backtester (E3-US5): replays history through the same Engine, strategy classes,
risk manager and paper fill model that paper/live mode uses.

Each strategy gets its own engine and the same starting capital, so results are
directly comparable with each other and with the baselines (E3-US6).
"""

import copy
import itertools
import time
from dataclasses import dataclass, field
from typing import Any

from backtest.metrics import summarize
from data.market_state import MarketState
from engine.core import Engine
from engine.portfolio import Book, Portfolio
from execution.paper import PaperConfig, PaperSimulator
from observability.events import Event, MemorySink
from risk.kill_switch import KillSwitch
from risk.manager import RiskLimits, RiskManager
from strategies import registry

# Backtests measure strategy behaviour, so by default risk only enforces cash and
# no-shorting. Pass the live RiskLimits to see how the limits would have bitten.
UNCONSTRAINED = RiskLimits(
    capital_cap=float("inf"),
    max_drawdown_pct=1.01,
    daily_loss_pct=1.01,
    cash_buffer_pct=0.0,
)

BASELINES = [
    {"type": "buy_and_hold", "name": "baseline_buy_and_hold"},
    {"type": "noop", "name": "baseline_noop"},
]


class _FillRecorder(MemorySink):
    def __init__(self) -> None:
        super().__init__(maxlen=1_000_000)
        self.trades: list[dict[str, Any]] = []

    def emit(self, event: Event) -> None:
        if event.kind == "fill":
            self.trades.append(event.data)
        elif event.kind in ("halt", "risk_reject", "strategy_error"):
            super().emit(event)


@dataclass
class BacktestResult:
    name: str
    type: str
    params: dict[str, Any]
    timestamps: list = field(default_factory=list)
    equity: list[float] = field(default_factory=list)
    prices: list[float] = field(default_factory=list)
    trades: list[dict[str, Any]] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    events_per_sec: float = 0.0
    halted: str = ""
    rejects: int = 0


def run_strategy(
    spec: dict[str, Any],
    states: list[MarketState],
    initial_cash: float = 10_000.0,
    paper: PaperConfig | None = None,
    limits: RiskLimits = UNCONSTRAINED,
) -> BacktestResult:
    spec = copy.deepcopy(spec)
    pair = states[0].pair if states else spec.get("pair", "")
    spec.setdefault("pair", pair)
    strat = registry.build(spec)
    book = Book(strat.name, initial_cash)
    portfolio = Portfolio({strat.name: book})
    sim = PaperSimulator(paper or PaperConfig(), venue="backtest")
    risk = RiskManager(limits, KillSwitch(path=None))
    sink = _FillRecorder()
    engine = Engine([strat], portfolio, sim, risk, events=sink)

    res = BacktestResult(strat.name, spec["type"], spec.get("params", {}))
    t0 = time.perf_counter()
    for s in states:
        if s.pair != strat.pair:
            continue
        engine.on_market_state(s)
        res.timestamps.append(s.timestamp)
        res.equity.append(book.equity())
        res.prices.append(s.price)
    elapsed = time.perf_counter() - t0
    res.events_per_sec = len(res.equity) / elapsed if elapsed > 0 else float("inf")
    res.trades = sink.trades
    res.halted = engine.halt_reason
    res.rejects = len(sink.by_kind.get("risk_reject", []))
    res.metrics = summarize(
        res.equity,
        res.timestamps,
        book.closed_trade_pnls,
        book.trades,
        book.fees_paid,
        book.gas_paid,
    )
    return res


def run_all(
    specs: list[dict[str, Any]],
    states: list[MarketState],
    include_baselines: bool = True,
    **kwargs: Any,
) -> list[BacktestResult]:
    names = {s["name"] for s in specs}
    extra = (
        [b for b in BASELINES if b["name"] not in names] if include_baselines else []
    )
    return [run_strategy(s, states, **kwargs) for s in specs + extra]


def sensitivity(
    spec: dict[str, Any],
    grid: dict[str, list[Any]],
    states: list[MarketState],
    **kwargs: Any,
) -> list[dict[str, Any]]:
    """Re-run one strategy over every combination in ``grid`` (E5-US3)."""
    keys = list(grid)
    rows = []
    for combo in itertools.product(*(grid[k] for k in keys)):
        s = copy.deepcopy(spec)
        s.setdefault("params", {}).update(dict(zip(keys, combo)))
        r = run_strategy(s, states, **kwargs)
        rows.append({**dict(zip(keys, combo)), **r.metrics})
    return rows
