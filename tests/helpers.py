from datetime import datetime, timedelta, timezone

from data.market_state import MarketState
from engine.core import Engine
from engine.portfolio import Book, Portfolio
from execution.paper import PaperConfig, PaperSimulator
from observability.events import MemorySink
from risk.kill_switch import KillSwitch
from risk.manager import RiskLimits, RiskManager

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
PAIR = "WETH/USDC"


def ms(price, i=0, pair=PAIR, step=timedelta(hours=1), **kw):
    kw.setdefault("open", price)
    kw.setdefault("high", price)
    kw.setdefault("low", price)
    return MarketState("test", pair, T0 + i * step, price, **kw)


def series(prices, **kw):
    return [ms(p, i, **kw) for i, p in enumerate(prices)]


NO_COSTS = PaperConfig(fee_bps=0, slippage_bps=0, gas_per_tx=0, model_impact=False)
LOOSE = RiskLimits(
    capital_cap=1e12, max_drawdown_pct=1.01, daily_loss_pct=1.01, cash_buffer_pct=0
)


def make_engine(strategies, cash=1000.0, limits=LOOSE, paper=NO_COSTS, kill=None):
    books = {s.name: Book(s.name, cash) for s in strategies}
    portfolio = Portfolio(books)
    sim = PaperSimulator(paper)
    risk = RiskManager(limits, kill or KillSwitch(path=None))
    sink = MemorySink()
    return Engine(strategies, portfolio, sim, risk, events=sink), sink
