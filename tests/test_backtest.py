"""E3-US5, E3-US6, E5-US3: backtester, baselines, metrics, reports, NFR speed."""

import pytest

from backtest import metrics, report
from backtest.__main__ import main as backtest_main
from backtest.runner import run_all, run_strategy, sensitivity
from data.history import load_csv, save_csv, synthetic
from engine import settings
from execution.paper import PaperConfig
from tests.helpers import NO_COSTS


def test_metrics_known_values():
    eq = [100, 110, 99, 120]
    assert metrics.max_drawdown(eq) == pytest.approx(0.1)
    assert metrics.returns([100, 110]) == [pytest.approx(0.1)]
    assert metrics.sharpe([100, 100, 100], 365) == 0.0
    assert metrics.periods_per_year(
        [s.timestamp for s in synthetic(5)]
    ) == pytest.approx(365)


def test_summary_win_rate():
    s = metrics.summarize([100, 120], [], [5, -1, 3], 6, 1.0, 0.1)
    assert s["win_rate"] == pytest.approx(2 / 3)
    assert s["total_return"] == pytest.approx(0.2)


def test_buy_and_hold_tracks_price_minus_costs():
    states = synthetic(300, seed=11)
    r = run_strategy(
        {"type": "buy_and_hold", "name": "bh", "params": {"position_pct": 1.0}},
        states,
        10_000,
        NO_COSTS,
    )
    # bought at bar 1's open (next-bar fill), so return = last close / bar-1 open
    expected = states[-1].price / states[1].open - 1
    assert r.metrics["total_return"] == pytest.approx(expected, rel=1e-9)


def test_run_all_adds_baselines_and_same_capital():
    states = synthetic(250)
    res = run_all(
        [
            {
                "type": "ta",
                "name": "ta",
                "params": {"rules": [{"type": "ma_cross", "fast": 5, "slow": 20}]},
            }
        ],
        states,
        initial_cash=5000,
    )
    names = [r.name for r in res]
    assert names == ["ta", "baseline_buy_and_hold", "baseline_noop"]
    assert all(r.equity[0] == pytest.approx(5000, rel=0.01) for r in res)
    assert res[-1].metrics["total_return"] == 0.0


def test_costs_reduce_returns():
    states = synthetic(300)
    spec = {
        "type": "ta",
        "name": "ta",
        "params": {"rules": [{"type": "ma_cross", "fast": 3, "slow": 8}]},
    }
    free = run_strategy(spec, states, paper=NO_COSTS)
    costly = run_strategy(spec, states, paper=PaperConfig(fee_bps=50, slippage_bps=50))
    assert costly.metrics["end_equity"] < free.metrics["end_equity"]
    assert costly.metrics["fees"] > 0


def test_replay_faster_than_1000_events_per_second():
    """BRD §7 NFR: backtest replay >1000 events/sec."""
    states = synthetic(3000)
    spec = {
        "type": "ta",
        "name": "ta",
        "params": {
            "rules": [
                {"type": "ma_cross", "fast": 20, "slow": 50},
                {"type": "rsi"},
                {"type": "bollinger"},
            ]
        },
    }
    assert run_strategy(spec, states).events_per_sec > 1000


def test_sensitivity_grid_runs_every_combination():
    rows = sensitivity(
        {"type": "range", "name": "r", "params": {}},
        {"width_pct": [0.1, 0.2], "levels": [3, 5]},
        synthetic(200),
    )
    assert len(rows) == 4 and {r["levels"] for r in rows} == {3, 5}


def test_report_files_written(tmp_path):
    res = run_all([], synthetic(100))
    md = report.write(tmp_path, res, "T", ["note"], ["### s"])
    text = md.read_text()
    assert "baseline_buy_and_hold" in text and "Sharpe" in text
    assert (tmp_path / "report.html").read_text().count("<polyline") == 2
    assert (
        (tmp_path / "trades_baseline_buy_and_hold.csv")
        .read_text()
        .startswith("strategy")
    )
    assert (tmp_path / "equity.csv").exists()


def test_ml_train_cli_holds_out_test_period(tmp_path, capsys):
    from ml.model import LogisticModel
    from ml.train import main as train_main

    save_csv(tmp_path / "h.csv", synthetic(300))
    out = tmp_path / "m.json"
    assert train_main(["--data", str(tmp_path / "h.csv"), "--out", str(out)]) == 0
    text = capsys.readouterr().out
    assert "test  samples" in text and "baseline" in text
    assert LogisticModel.load(out).trained_on > 0


def test_csv_roundtrip(tmp_path):
    states = synthetic(10)
    save_csv(tmp_path / "x.csv", states)
    back = load_csv(tmp_path / "x.csv", "v", "WETH/USDC")
    assert [s.price for s in back] == pytest.approx([s.price for s in states])
    assert back[0].timestamp == states[0].timestamp


def test_backtest_cli_on_synthetic_with_default_config(tmp_path, capsys):
    args = ["--synthetic", "--no-sensitivity", "--out", str(tmp_path)]
    assert backtest_main(args) == 0
    out = capsys.readouterr().out
    for name in ("range_grid", "ta_ma_cross", "ml_logit", "baseline_noop"):
        assert name in out
    assert "events/sec" in (tmp_path / "report.md").read_text()


def test_backtest_cli_missing_data(tmp_path, capsys):
    assert backtest_main(["--data", str(tmp_path / "none.csv")]) == 1


def test_default_config_loads_and_builds():
    cfg = settings.load()
    strategies = settings.strategies(cfg)
    assert {s.name for s in strategies} >= {"range_grid", "ta_ma_cross", "ml_logit"}
    p = settings.portfolio(cfg)
    assert p.equity() == sum(s["allocation"] for s in cfg["strategies"])
    limits = settings.risk_limits(cfg)
    assert limits.capital_cap <= p.equity()
    for s in cfg["strategies"]:
        size = s["params"].get("position_pct", s["params"].get("budget_pct", 0))
        assert size <= limits.max_position_pct, s["name"]
