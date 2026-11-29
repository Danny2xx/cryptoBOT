from datetime import date, datetime, timedelta, timezone

import pytest

from engine.config import Config
from observability.journal import Journal
from risk.pre_trade import AccountState
from engine.paper_bot import run_once
from strategies.ma200_trend import Bar, InsufficientData, evaluate

NOW = datetime(2026, 10, 18, 7, 0, tzinfo=timezone.utc)


def make_bars(
    last_close: float,
    n: int = 200,
    base: float = 100.0,
    closed_at=NOW - timedelta(hours=2),
):
    start = date(2026, 10, 17) - timedelta(days=n - 1)
    bars = [Bar(start + timedelta(days=i), base) for i in range(n - 1)]
    bars.append(Bar(date(2026, 10, 17), last_close, closed_at))
    return bars


class FakeBroker:
    def __init__(self, bars, qty=0.0, acct=None, open_orders=0, fail=None):
        self.bars, self.qty, self.open_orders, self.fail = bars, qty, open_orders, fail
        self.acct = acct or AccountState(equity=10_000, last_equity=10_000, cash=10_000)
        self.submitted = []

    def completed_daily_bars(self, symbol, now):
        if self.fail:
            raise self.fail
        return self.bars

    def account(self):
        return self.acct

    def position_qty(self, symbol):
        return self.qty

    def open_order_count(self, symbol):
        return self.open_orders

    def submit(self, symbol, side, client_order_id, notional=None, qty=None):
        self.submitted.append((side, client_order_id, notional, qty))
        return f"order-{len(self.submitted)}"


@pytest.fixture
def cfg(tmp_path):
    return Config(db_path=tmp_path / "j.db", pause_file=tmp_path / "PAUSE")


@pytest.fixture
def journal(cfg):
    return Journal(cfg.db_path)


# --- strategy rules -------------------------------------------------------------------


def ma_of(last_close):
    return (199 * 100 + last_close) / 200


def test_buy_when_close_at_least_1pct_above_ma(cfg):
    assert evaluate(make_bars(103), has_position=False, cfg=cfg).action == "BUY"


def test_hold_between_bands_when_flat(cfg):
    assert evaluate(make_bars(100.5), has_position=False, cfg=cfg).action == "HOLD"


def test_hold_between_bands_when_long(cfg):
    assert evaluate(make_bars(98), has_position=True, cfg=cfg).action == "HOLD"


def test_sell_when_close_at_least_3pct_below_ma(cfg):
    assert evaluate(make_bars(96), has_position=True, cfg=cfg).action == "SELL"


def test_never_shorts(cfg):
    assert evaluate(make_bars(50), has_position=False, cfg=cfg).action == "HOLD"


def test_ma_includes_latest_bar(cfg):
    assert evaluate(make_bars(103), False, cfg).ma == pytest.approx(ma_of(103))


def test_insufficient_history(cfg):
    with pytest.raises(InsufficientData):
        evaluate(make_bars(103, n=150), False, cfg)


# --- run loop -------------------------------------------------------------------------


def test_dry_run_never_submits(cfg, journal):
    b = FakeBroker(make_bars(103))
    assert run_once(cfg, b, journal, NOW, submit=False) == "DRY_RUN"
    assert b.submitted == []


def test_buy_sizes_at_10pct_of_equity(cfg, journal):
    b = FakeBroker(make_bars(103))
    assert (
        run_once(cfg, b, journal, NOW, submit=True, confirm=lambda _: True)
        == "SUBMITTED"
    )
    assert b.submitted == [("BUY", "ma200-v1-2026-10-17-BUY", 1000.0, None)]


def test_sell_closes_full_position(cfg, journal):
    b = FakeBroker(make_bars(96), qty=0.0123)
    run_once(cfg, b, journal, NOW, submit=True, confirm=lambda _: True)
    assert b.submitted == [("SELL", "ma200-v1-2026-10-17-SELL", None, 0.0123)]


def test_no_duplicate_order_after_restart(cfg):
    run_once(
        cfg, FakeBroker(make_bars(103)), Journal(cfg.db_path), NOW, True, lambda _: True
    )
    # Simulate a restart: fresh journal connection, broker hasn't reported the fill yet.
    b2 = FakeBroker(make_bars(103))
    assert (
        run_once(cfg, b2, Journal(cfg.db_path), NOW, True, lambda _: True)
        == "DUPLICATE"
    )
    assert b2.submitted == []


def test_pending_order_blocks_new_order(cfg, journal):
    b = FakeBroker(make_bars(103), open_orders=1)
    assert run_once(cfg, b, journal, NOW, True, lambda _: True) == "BLOCKED"
    assert b.submitted == []


def test_connection_failure_is_flagged_and_no_order(cfg, journal):
    b = FakeBroker(make_bars(103), fail=ConnectionError("timeout"))
    assert run_once(cfg, b, journal, NOW, True, lambda _: True) == "ERROR"
    assert b.submitted == []
    assert "timeout" in journal.last_run()["detail"]


def test_order_rejection_is_recorded(cfg, journal):
    b = FakeBroker(make_bars(103))
    b.submit = lambda *a, **k: (_ for _ in ()).throw(
        RuntimeError("insufficient balance")
    )
    assert run_once(cfg, b, journal, NOW, True, lambda _: True) == "ERROR"
    assert not journal.already_submitted("ma200-v1-2026-10-17-BUY")


def test_stale_data_stops_run(cfg, journal):
    b = FakeBroker(make_bars(103, closed_at=NOW - timedelta(days=3)))
    assert run_once(cfg, b, journal, NOW, True, lambda _: True) == "ERROR"
    assert b.submitted == []


def test_empty_data_stops_run(cfg, journal):
    assert run_once(cfg, FakeBroker([]), journal, NOW, True, lambda _: True) == "ERROR"


def test_pause_file_blocks_all_orders(cfg, journal):
    cfg.pause_file.touch()
    for bars, qty in [(make_bars(103), 0.0), (make_bars(96), 1.0)]:
        b = FakeBroker(bars, qty=qty)
        assert run_once(cfg, b, journal, NOW, True, lambda _: True) == "BLOCKED"
        assert b.submitted == []


def test_daily_loss_limit_blocks_buys_not_exits(cfg, journal):
    down = AccountState(equity=9_700, last_equity=10_000, cash=9_700)
    assert (
        run_once(
            cfg,
            FakeBroker(make_bars(103), acct=down),
            journal,
            NOW,
            True,
            lambda _: True,
        )
        == "BLOCKED"
    )
    assert (
        run_once(
            cfg,
            FakeBroker(make_bars(96), qty=1.0, acct=down),
            journal,
            NOW,
            True,
            lambda _: True,
        )
        == "SUBMITTED"
    )


def test_declined_confirmation_submits_nothing(cfg, journal):
    b = FakeBroker(make_bars(103))
    assert run_once(cfg, b, journal, NOW, True, lambda _: False) == "DECLINED"
    assert b.submitted == []


def test_no_trade_decisions_are_recorded(cfg, journal):
    run_once(cfg, FakeBroker(make_bars(100.5)), journal, NOW)
    row = journal.last_run()
    assert (
        row["outcome"] == "NO_TRADE"
        and row["signal"] == "HOLD"
        and row["bar_date"] == "2026-10-17"
    )
