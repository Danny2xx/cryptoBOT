"""E3-US1..US4 and E3-US6: strategy interface, rule-based, TA, ML, baselines."""

from datetime import date, timedelta

import pytest

from engine.config import Config
from execution.orders import Side
from strategies import registry
from strategies.baselines import BuyAndHold, NoOp
from strategies.indicators import EMA, RSI, SMA, Bollinger
from strategies.ma200_trend import Bar, evaluate
from strategies.range_rule import (
    BUY_RESTING,
    EMPTY,
    HELD,
    SELL_RESTING,
    RangeStrategy,
)
from strategies.ta_signal import TASignalStrategy, build_rule
from tests.helpers import make_engine, ms, series

# --- indicators -----------------------------------------------------------------------


def test_sma_rolls():
    s = SMA(3)
    assert [s.update(x) for x in [1, 2, 3, 4]] == [None, None, 2.0, 3.0]


def test_ema_seeds_with_sma_then_smooths():
    e = EMA(3)
    vals = [e.update(x) for x in [1, 2, 3, 4]]
    assert vals[:2] == [None, None] and vals[2] == 2.0
    assert vals[3] == pytest.approx(0.5 * 4 + 0.5 * 2.0)


def test_rsi_extremes():
    up = RSI(3)
    assert [up.update(x) for x in [1, 2, 3, 4]][-1] == 100.0
    down = RSI(3)
    assert [down.update(x) for x in [4, 3, 2, 1]][-1] == pytest.approx(0.0)


def test_bollinger_bands_symmetric():
    b = Bollinger(4, 2)
    out = [b.update(x) for x in [1, 3, 1, 3]][-1]
    assert out == pytest.approx((2.0, 4.0, 0.0))


# --- interface + registry -------------------------------------------------------------


def test_registry_builds_every_type():
    for kind in registry.STRATEGIES:
        params = {"width_pct": 0.1} if kind == "range" else {}
        s = registry.build(
            {"type": kind, "name": kind, "pair": "A/B", "params": params}
        )
        assert s.name == kind


def test_registry_rejects_unknown():
    with pytest.raises(ValueError):
        registry.build({"type": "nope", "name": "x", "pair": "A/B"})


def test_order_ids_unique_and_traceable():
    s = NoOp("n", "A/B")
    a, b = s.buy(1, ms(1), "x"), s.buy(1, ms(1), "x")
    assert a.client_order_id != b.client_order_id
    assert a.client_order_id.startswith("n-20260101T000000-BUY")


# --- baselines ------------------------------------------------------------------------


def test_noop_never_trades():
    eng, sink = make_engine([NoOp("noop", "WETH/USDC")])
    for s in series([100, 50, 200]):
        eng.on_market_state(s)
    assert eng.portfolio.books["noop"].equity() == 1000


def test_buy_and_hold_buys_once_and_tracks_price():
    bh = BuyAndHold("bh", "WETH/USDC", {"position_pct": 1.0})
    eng, _ = make_engine([bh])
    for s in series([100, 100, 150, 200]):
        eng.on_market_state(s)
    book = eng.portfolio.books["bh"]
    assert book.trades == 1
    assert book.equity() == pytest.approx(2000)


# --- rule-based range (E3-US2) --------------------------------------------------------


def test_range_places_staged_limit_buys_below_price():
    r = RangeStrategy("r", "WETH/USDC", {"lower": 80, "upper": 120, "levels": 4})
    eng, _ = make_engine([r])
    eng.on_market_state(ms(105))
    buys = eng.executor.open_orders()
    assert sorted(o.limit_price for o in buys) == [80, 90, 100]
    assert all(o.side == Side.BUY for o in buys)


def test_range_buy_fill_places_sell_one_step_up_then_rearms():
    r = RangeStrategy("r", "WETH/USDC", {"lower": 80, "upper": 120, "levels": 4})
    eng, _ = make_engine([r])
    eng.on_market_state(ms(105, 0))
    eng.on_market_state(ms(99, 1, low=99))  # fills the 100 buy; sell placed at 110
    assert r.state[2] == SELL_RESTING
    sells = [o for o in eng.executor.open_orders() if o.side == Side.SELL]
    assert [o.limit_price for o in sells] == [110]
    eng.on_market_state(ms(111, 3, high=111))
    assert r.state[2] == BUY_RESTING  # sold, then re-armed in the same step
    assert eng.portfolio.books["r"].realized_pnl > 0


def test_range_width_pct_anchors_on_first_price():
    r = RangeStrategy("r", "WETH/USDC", {"width_pct": 0.2, "levels": 2})
    eng, _ = make_engine([r])
    eng.on_market_state(ms(100))
    assert (r.lower, r.upper) == (pytest.approx(80), pytest.approx(120))


def test_range_stop_loss_sells_everything():
    r = RangeStrategy(
        "r", "WETH/USDC", {"lower": 80, "upper": 120, "levels": 4, "stop_below": 75}
    )
    eng, _ = make_engine([r])
    for i, p in enumerate([105, 85, 85, 70, 70]):
        eng.on_market_state(ms(p, i, low=p))
    assert eng.portfolio.books["r"].position("WETH/USDC") == 0
    assert r.stopped


def test_range_rejected_order_rearms_level():
    r = RangeStrategy("r", "WETH/USDC", {"lower": 80, "upper": 120, "levels": 4})
    o = r.buy(1, ms(100), "x", limit_price=90)
    r.order_level[o.client_order_id] = 1
    r.state[1] = BUY_RESTING
    r.on_reject(o)
    assert r.state[1] == EMPTY


def test_range_state_roundtrip_resets_resting():
    r = RangeStrategy("r", "WETH/USDC", {"lower": 80, "upper": 120, "levels": 4})
    r.state = [HELD, BUY_RESTING, EMPTY, "sell_resting"]
    r2 = RangeStrategy("r", "WETH/USDC", {"lower": 1, "upper": 2, "levels": 4})
    r2.set_state(r.get_state())
    assert r2.state == [HELD, EMPTY, EMPTY, HELD]
    assert r2.lower == 80


def test_range_needs_valid_range():
    with pytest.raises(ValueError):
        RangeStrategy("r", "A/B", {"lower": 10, "upper": 5})
    with pytest.raises(ValueError):
        RangeStrategy("r", "A/B", {})


# --- TA (E3-US3) ----------------------------------------------------------------------


def test_ma_cross_enters_and_exits():
    ta = TASignalStrategy(
        "ta", "WETH/USDC", {"rules": [{"type": "ma_cross", "fast": 2, "slow": 4}]}
    )
    eng, _ = make_engine([ta])
    prices = [10, 10, 10, 10, 12, 14, 14, 9, 8, 7, 7]
    for i, p in enumerate(prices):
        eng.on_market_state(ms(p, i))
    book = eng.portfolio.books["ta"]
    assert book.trades == 2 and book.position("WETH/USDC") == 0


def test_ta_all_mode_needs_every_rule():
    params = {
        "rules": [
            {"type": "ma_cross", "fast": 2, "slow": 3},
            {"type": "rsi", "length": 2, "buy_below": 5, "sell_above": 95},
        ],
        "entry_mode": "all",
    }
    ta = TASignalStrategy("ta", "WETH/USDC", params)
    eng, _ = make_engine([ta])
    for i, p in enumerate([10, 11, 12, 13, 14]):  # uptrend: cross yes, RSI not < 5
        eng.on_market_state(ms(p, i))
    assert eng.portfolio.books["ta"].trades == 0


def test_bollinger_rule_votes_mean_reversion():
    rule = build_rule({"type": "bollinger", "length": 3, "k": 1.0})
    votes = [rule.vote(p) for p in [10, 10, 10, 5]]
    assert votes[-1] == 1


def test_unknown_rule_rejected():
    with pytest.raises(ValueError):
        build_rule({"type": "macd"})
    with pytest.raises(ValueError):
        build_rule({"type": "ma_cross", "fast": 5, "slow": 5})


def test_ma_band_rule_matches_original_ma200_bot():
    """The 200D MA paper bot's rules, run through the new TA interface, agree with
    the original evaluate() on the same prices."""
    cfg = Config()
    closes = [100.0] * 199 + [103.0]
    start = date(2026, 1, 1)
    bars = [Bar(start + timedelta(days=i), c) for i, c in enumerate(closes)]
    assert evaluate(bars, has_position=False, cfg=cfg).action == "BUY"
    rule = build_rule({"type": "ma_band", "length": 200})
    votes = [rule.vote(c) for c in closes]
    assert votes[-1] == 1


def test_ta_warmup_does_not_trade():
    ta = TASignalStrategy(
        "ta", "WETH/USDC", {"rules": [{"type": "ma_cross", "fast": 2, "slow": 3}]}
    )
    eng, _ = make_engine([ta])
    for i, p in enumerate([1, 2, 3, 4, 5]):
        ta.warmup(ms(p, i))
    assert eng.portfolio.books["ta"].trades == 0
    assert ta.last_votes == [1]
