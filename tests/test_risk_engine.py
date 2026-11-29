"""E2-US3 paper fills, E4-US2..US4 risk + kill switch, engine lifecycle."""

import json

import pytest

from engine.portfolio import Book, Portfolio
from execution.orders import Fill, Order, Side
from execution.paper import PaperConfig, PaperSimulator
from risk import kill_switch
from risk.kill_switch import KillSwitch
from risk.manager import RiskLimits, RiskManager
from strategies.base import Strategy
from strategies.baselines import BuyAndHold
from tests.helpers import LOOSE, NO_COSTS, PAIR, T0, make_engine, ms


def order(side=Side.BUY, qty=1.0, strategy="s", limit=None, coid="o1"):
    return Order(strategy, PAIR, side, qty, coid, limit)


# --- paper simulator ------------------------------------------------------------------


def test_market_order_fills_next_event_at_open_with_costs():
    sim = PaperSimulator(
        PaperConfig(fee_bps=10, slippage_bps=20, gas_per_tx=0.5, model_impact=False)
    )
    assert sim.submit(order(qty=2), ms(100, 0)) == []
    fills = sim.on_market(ms(110, 1, open=105))
    (f,) = fills
    assert f.price == pytest.approx(105 * 1.002)
    assert f.fee == pytest.approx(105 * 1.002 * 2 * 0.001)
    assert f.gas == 0.5
    assert sim.balances()["WETH"] == 2


def test_sell_slippage_is_below_price():
    sim = PaperSimulator(PaperConfig(slippage_bps=50, model_impact=False))
    sim.submit(order(Side.SELL), ms(100))
    (f,) = sim.on_market(ms(100, 1))
    assert f.price == pytest.approx(99.5)


def test_price_impact_and_max_impact_drop():
    sim = PaperSimulator(PaperConfig(slippage_bps=0, max_impact=0.05))
    sim.submit(order(qty=1), ms(100))
    (f,) = sim.on_market(ms(100, 1, liquidity=10_000))  # 100 / 10000 = 1%
    assert f.price == pytest.approx(101)
    sim.submit(order(qty=10, coid="big"), ms(100))
    assert sim.on_market(ms(100, 2, liquidity=10_000)) == []  # 10% impact
    assert sim.dropped and "impact" in sim.dropped[0][1]


def test_limit_orders_rest_until_crossed_and_fill_at_limit_or_better():
    sim = PaperSimulator(NO_COSTS)
    sim.submit(order(limit=95), ms(100))
    assert sim.on_market(ms(98, 1, low=96)) == []
    (f,) = sim.on_market(ms(97, 2, low=94, open=97))
    assert f.price == 95
    sim.submit(order(Side.SELL, limit=105, coid="s"), ms(100))
    (g,) = sim.on_market(ms(108, 3, open=108, high=110))
    assert g.price == 108  # gapped through the limit: filled at the better open


def test_cancel_all_returns_everything():
    sim = PaperSimulator()
    sim.submit(order(coid="a"), ms(1))
    sim.submit(order(limit=1, coid="b"), ms(1))
    assert {o.client_order_id for o in sim.cancel_all()} == {"a", "b"}
    assert sim.open_orders() == []


# --- book accounting ------------------------------------------------------------------


def test_book_round_trip_pnl_includes_costs():
    b = Book("s", 1000)
    b.apply_fill(Fill(order(), 100, 2, 1.0, 0.5, T0))
    b.mark(PAIR, 110)
    assert b.equity() == pytest.approx(1000 - 1.5 + 20)
    b.apply_fill(Fill(order(Side.SELL), 110, 2, 1.0, 0.5, T0))
    assert b.realized_pnl == pytest.approx(20 - 3)
    assert b.position(PAIR) == 0 and b.closed_trade_pnls == [pytest.approx(17)]


def test_portfolio_drawdown_and_daily_change():
    b = Book("s", 1000)
    p = Portfolio({"s": b})
    b.apply_fill(Fill(order(qty=10), 100, 10, 0, 0, T0))
    p.mark(PAIR, 100, T0.date())
    p.mark(PAIR, 80, T0.date())
    assert p.drawdown() == pytest.approx(0.2)
    assert p.daily_change() == pytest.approx(-0.2)


# --- risk checks (E4-US4) -------------------------------------------------------------


def portfolio(cash=1000.0, held=0.0, price=100.0):
    b = Book("s", cash)
    if held:
        b.apply_fill(Fill(order(qty=held), price, held, 0, 0, T0))
        b.cash = cash - held * price
    p = Portfolio({"s": b})
    p.mark(PAIR, price, T0.date())
    return p


def check(o, p, limits=LOOSE, open_orders=(), kill=None):
    rm = RiskManager(limits, kill or KillSwitch(path=None))
    return rm.check(o, 100.0, p, list(open_orders))


def test_clean_order_passes():
    assert check(order(qty=1), portfolio()) == []


def test_insufficient_cash():
    assert "insufficient cash" in check(order(qty=11), portfolio())[0]


def test_position_size_limit():
    lim = RiskLimits(**{**LOOSE.__dict__, "max_position_pct": 0.3})
    assert any("position" in r for r in check(order(qty=4), portfolio(), lim))


def test_capital_cap_enforced_including_resting_orders():
    lim = RiskLimits(**{**LOOSE.__dict__, "capital_cap": 250})
    resting = [order(qty=2, limit=100, coid="r")]
    assert check(order(qty=1), portfolio(), lim) == []
    reasons = check(order(qty=1), portfolio(), lim, resting)
    assert any("capital cap" in r for r in reasons)


def test_total_exposure_limit():
    lim = RiskLimits(**{**LOOSE.__dict__, "max_total_exposure_pct": 0.5})
    assert any("exposure" in r for r in check(order(qty=6), portfolio(), lim))


def test_daily_loss_blocks_buys_not_sells():
    lim = RiskLimits(**{**LOOSE.__dict__, "daily_loss_pct": 0.05})
    p = portfolio(held=5)
    p.mark(PAIR, 80, T0.date())  # -10% today
    assert any("daily loss" in r for r in check(order(qty=1), p, lim))
    assert check(order(Side.SELL, qty=5), p, lim) == []


def test_drawdown_blocks_buys_and_reports_breach():
    lim = RiskLimits(**{**LOOSE.__dict__, "max_drawdown_pct": 0.1})
    p = portfolio(held=5)
    p.mark(PAIR, 70, T0.date())
    assert any("drawdown" in r for r in check(order(qty=1), p, lim))
    assert "drawdown" in RiskManager(lim, KillSwitch(None)).breach(p)


def test_no_shorting_counts_resting_sells():
    p = portfolio(held=2)
    assert check(order(Side.SELL, qty=3), p)
    resting = [order(Side.SELL, qty=2, limit=120, coid="r")]
    assert check(order(Side.SELL, qty=1), p, open_orders=resting)


def test_max_order_notional():
    lim = RiskLimits(**{**LOOSE.__dict__, "max_order_notional": 50})
    assert "max" in check(order(qty=1), portfolio(), lim)[0]


def test_kill_switch_rejects_everything():
    ks = KillSwitch(None)
    ks.trip("test")
    assert (
        "kill switch" in check(order(Side.SELL, qty=0.1), portfolio(held=1), kill=ks)[0]
    )


def test_unknown_strategy_and_bad_qty():
    assert check(order(strategy="ghost"), portfolio())
    assert check(order(qty=0), portfolio())


# --- kill switch (E4-US3) -------------------------------------------------------------


def test_kill_switch_file_roundtrip(tmp_path):
    ks = KillSwitch(tmp_path / "KILL")
    assert not ks.active()
    ks.trip("halt now", "daniel")
    assert ks.active() and ks.reason() == "halt now"
    assert json.loads((tmp_path / "KILL").read_text())["operator"] == "daniel"
    ks.clear()
    assert not ks.active() and ks.info() is None


def test_kill_switch_cli(tmp_path, capsys):
    path = str(tmp_path / "K")
    kill_switch.main(["on", "--reason", "drill", "--path", path])
    kill_switch.main(["status", "--path", path])
    assert "drill" in capsys.readouterr().out
    kill_switch.main(["off", "--path", path])
    kill_switch.main(["status", "--path", path])
    assert "inactive" in capsys.readouterr().out


# --- engine lifecycle -----------------------------------------------------------------


class Grid(Strategy):
    def receive(self, state):
        return [self.buy(1, state, "resting", limit_price=state.price * 0.5)]


def test_kill_switch_halts_engine_and_cancels_orders():
    ks = KillSwitch(None)
    g = Grid("g", PAIR)
    eng, sink = make_engine([g], kill=ks)
    eng.on_market_state(ms(100, 0))
    assert eng.executor.open_orders()
    ks.trip("manual")
    eng.on_market_state(ms(100, 1))
    assert eng.halted and eng.executor.open_orders() == []
    (halt,) = sink.recent("halt")
    assert halt["reason"] == "manual" and halt["cancelled"]
    eng.on_market_state(ms(100, 2))
    assert eng.executor.open_orders() == []  # stays halted


def test_drawdown_breach_trips_kill_switch_automatically():
    ks = KillSwitch(None)
    lim = RiskLimits(**{**LOOSE.__dict__, "max_drawdown_pct": 0.1})
    eng, sink = make_engine(
        [BuyAndHold("bh", PAIR, {"position_pct": 1})], limits=lim, kill=ks
    )
    for i, p in enumerate([100, 100, 100, 85]):
        eng.on_market_state(ms(p, i))
    assert eng.halted and ks.active()
    assert ks.info()["operator"] == "risk-manager"


class Boom(Strategy):
    def receive(self, state):
        raise RuntimeError("model blew up")


def test_one_failing_strategy_does_not_stop_others():
    eng, sink = make_engine([Boom("boom", PAIR), BuyAndHold("bh", PAIR)])
    eng.on_market_state(ms(100, 0))
    eng.on_market_state(ms(100, 1))
    assert sink.recent("strategy_error")
    assert eng.portfolio.books["bh"].trades == 1


class FailingExecutor(PaperSimulator):
    def submit(self, order, state):
        raise ConnectionError("rpc down")


def test_execution_error_is_reported_not_raised():
    eng, sink = make_engine([BuyAndHold("bh", PAIR)])
    eng.executor = FailingExecutor()
    eng.on_market_state(ms(100))
    assert "rpc down" in sink.recent("order_error")[0]["error"]


def test_every_event_for_one_market_update_shares_a_trace_id():
    eng, sink = make_engine([BuyAndHold("bh", PAIR)])
    eng.on_market_state(ms(100, 0))
    ids = {e["trace_id"] for e in sink.recent()}
    assert len(ids) == 1 and "-" not in ids


def test_engine_requires_a_book_per_strategy():
    from engine.core import Engine

    with pytest.raises(ValueError):
        Engine(
            [BuyAndHold("x", PAIR)],
            Portfolio({}),
            PaperSimulator(),
            RiskManager(LOOSE, KillSwitch(None)),
        )


def test_snapshot_shape():
    eng, _ = make_engine([BuyAndHold("bh", PAIR)])
    eng.on_market_state(ms(100))
    snap = eng.snapshot()
    assert snap["prices"][PAIR] == 100 and "bh" in snap["portfolio"]["books"]
