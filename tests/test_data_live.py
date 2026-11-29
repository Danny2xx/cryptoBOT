"""E2-US1, E2-US4, E4-US1, E4-US5, E4-US6: data, feed health, live safety, reconcile."""

from datetime import timedelta

import pytest

from data.candles import CandleAggregator
from data.feed_health import FeedMonitor
from data.store import TimescaleStore
from data.uniswap_v3 import price_from_sqrt
from engine.portfolio import Book, Portfolio
from engine.reconcile import expected_balances, reconcile
from execution import uniswap_v3 as dex
from execution.live_gate import (
    LiveAuthorization,
    LiveNotAuthorized,
    authorize_live,
    confirmation_phrase,
)
from execution.orders import Fill, Order, Side
from observability.events import Event, MemorySink
from tests.helpers import PAIR, T0, ms

# --- pool price (E2-US1) --------------------------------------------------------------


def sqrt_x96(token1_per_token0_raw: float) -> int:
    return int(token1_per_token0_raw**0.5 * 2**96)


def test_price_from_sqrt_weth_usdc():
    # 3000 USDC (6 dp) per WETH (18 dp), WETH is token0
    raw = 3000 * 10**6 / 10**18
    assert price_from_sqrt(sqrt_x96(raw), 18, 6, True) == pytest.approx(3000, rel=1e-9)


def test_price_from_sqrt_inverted_pool():
    # base is token1: pool quotes base per quote, we want quote per base
    raw = (1 / 3000) * 10**18 / 10**6  # token1(WETH) per token0(USDC) raw
    assert price_from_sqrt(sqrt_x96(raw), 6, 18, False) == pytest.approx(3000, rel=1e-6)


# --- candles --------------------------------------------------------------------------


def test_candle_aggregator_emits_completed_bars():
    agg = CandleAggregator(3600)
    ticks = [ms(p, 0, step=timedelta(minutes=1)) for p in []]
    t = [
        ms(100, 0, step=timedelta(minutes=20)),
        ms(105, 1, step=timedelta(minutes=20)),
        ms(95, 2, step=timedelta(minutes=20)),
        ms(101, 3, step=timedelta(minutes=20)),
    ]
    out = [agg.add(x) for x in ticks + t]
    done = [c for c in out if c]
    assert len(done) == 1
    c = done[0]
    assert (c.open, c.high, c.low, c.price) == (100, 105, 95, 95)
    assert c.timestamp == T0


# --- feed health (E2-US4) -------------------------------------------------------------


def test_feed_goes_stale_after_30s_and_recovers():
    now = [0.0]
    mon = FeedMonitor(30, clock=lambda: now[0])
    mon.register("pool")
    mon.update("pool")
    now[0] = 29
    assert mon.check() == ([], [])
    now[0] = 31
    assert mon.check() == (["pool"], [])
    assert mon.check() == ([], [])  # alert once per episode
    mon.update("pool")
    assert mon.check() == ([], ["pool"])
    assert mon.snapshot()["pool"]["stale"] is False


# --- store ----------------------------------------------------------------------------


class FakeCursor:
    def __init__(self, log):
        self.log = log

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        self.log.append((sql, params))


class FakeConn:
    def __init__(self):
        self.log = []
        self.autocommit = False

    def cursor(self):
        return FakeCursor(self.log)


def test_store_creates_hypertables_and_writes():
    conn = FakeConn()
    store = TimescaleStore(conn)
    assert conn.autocommit and any("create_hypertable" in s for s, _ in conn.log)
    store.write_tick(ms(100, liquidity=5.0))
    store.write_candle(ms(100), 3600)
    store.emit(Event("fill", {"x": 1}))
    inserts = [s for s, _ in conn.log if s.startswith("INSERT")]
    assert len(inserts) == 3


# --- live gate (E4-US1) ---------------------------------------------------------------


def test_live_requires_flag_operator_and_exact_phrase():
    sink = MemorySink()
    yes = lambda _: confirmation_phrase("dan")  # noqa: E731
    with pytest.raises(LiveNotAuthorized):
        authorize_live({}, "dan", yes, sink)
    with pytest.raises(LiveNotAuthorized):
        authorize_live({"LIVE_ENABLED": "true"}, "", yes, sink)
    with pytest.raises(LiveNotAuthorized):
        authorize_live({"LIVE_ENABLED": "true"}, "dan", lambda _: "yes", sink)
    assert sink.recent() == []
    auth = authorize_live({"LIVE_ENABLED": "true"}, "dan", yes, sink)
    assert auth.operator == "dan"
    (ev,) = sink.recent("live_enabled")
    assert ev["operator"] == "dan" and ev["at"]


def test_operator_can_come_from_env():
    sink = MemorySink()
    env = {"LIVE_ENABLED": "TRUE", "OPERATOR_ID": "amy"}
    assert authorize_live(env, None, lambda _: "GO LIVE amy", sink).operator == "amy"


def test_dex_executor_refuses_without_authorization():
    with pytest.raises(TypeError):
        dex.UniswapV3Executor(None, {}, [], dex.LiveLimits(), auth="yes please")


def test_dex_executor_refuses_without_key(monkeypatch):
    monkeypatch.delenv("HOT_WALLET_PRIVATE_KEY", raising=False)
    with pytest.raises(RuntimeError, match="HOT_WALLET_PRIVATE_KEY"):
        dex.UniswapV3Executor(
            None, {}, [], dex.LiveLimits(), LiveAuthorization("d", "t")
        )


# --- swap safety helpers (E4-US5) -----------------------------------------------------


def test_min_amount_out_applies_slippage_bound():
    assert dex.min_amount_out(1_000_000, 50) == 995_000


def test_approvals_are_exact_never_unlimited():
    assert dex.approval_needed(500, 0) == 500
    assert dex.approval_needed(500, 500) is None
    assert dex.approval_needed(500, 499) == 500
    assert dex.approval_needed(10**30, 0) < 2**256 - 1


def test_quote_must_be_close_to_engine_price():
    dex.check_quote(1.0, 0.996, 50)
    with pytest.raises(dex.SwapRejected):
        dex.check_quote(1.0, 0.99, 50)


def test_gas_cap():
    assert dex.fee_caps(10**8, 10**7, 0.5) == 2 * 10**8 + 10**7
    assert dex.fee_caps(2 * 10**8, 10**7, 0.3) == int(0.3e9)
    with pytest.raises(dex.SwapRejected):
        dex.fee_caps(10**9, 10**8, 0.5)


def test_units():
    assert dex.to_units(1.5, 6) == 1_500_000
    assert dex.from_units(1_500_000, 6) == 1.5


class FakeExec(dex.UniswapV3Executor):
    """Executor with the chain calls replaced, to test limit-order triggering."""

    def __init__(self):
        self.resting = []
        self.swaps = []

    def _swap(self, order, state):
        self.swaps.append(order)
        return Fill(order, state.price, order.qty, 0, 0, state.timestamp)


def test_dex_limit_orders_trigger_on_cross_and_cancel():
    ex = FakeExec()
    buy = Order("s", PAIR, Side.BUY, 1, "b", limit_price=95)
    sell = Order("s", PAIR, Side.SELL, 1, "s", limit_price=110)
    assert ex.submit(buy, ms(100)) == [] and ex.submit(sell, ms(100)) == []
    assert ex.on_market(ms(96)) == []
    (f,) = ex.on_market(ms(94))
    assert f.order is buy and ex.open_orders() == [sell]
    assert ex.cancel("s") is sell and ex.cancel("s") is None
    ex.submit(buy, ms(100))
    assert ex.cancel_all() == [buy]
    (m,) = ex.submit(Order("s", PAIR, Side.BUY, 1, "m"), ms(100))
    assert m.price == 100


# --- reconciliation (E4-US6) ----------------------------------------------------------


def books(held=0.0, cash=100.0):
    b = Book("s", cash)
    if held:
        b.apply_fill(Fill(Order("s", PAIR, Side.BUY, held, "x"), 10, held, 0, 0, T0))
    return Portfolio({"s": b})


def test_reconcile_match_and_extra_cash_ok():
    exp = expected_balances(books(held=2, cash=100), "USDC")
    assert exp == {"USDC": 80, "WETH": 2}
    assert reconcile(exp, {"USDC": 95, "WETH": 2, "ETH": 0.01}, "USDC", {"WETH"}) == []


def test_reconcile_detects_unrecorded_fill_and_missing_cash():
    exp = expected_balances(books(), "USDC")
    problems = reconcile(exp, {"USDC": 50, "WETH": 0.5}, "USDC", {"WETH"})
    assert len(problems) == 2
