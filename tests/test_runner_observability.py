"""Runner loop, kill-switch latency, state restore, dashboard, logs, metrics."""

import io
import json
import logging
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone

import pytest

from data.feed_health import FeedMonitor
from data.market_state import MarketState
from engine import main as engine_main
from engine.runner import Runner, load_state, save_state
from observability import dashboard, logs
from observability.events import (
    CompositeSink,
    Event,
    LogSink,
    MemorySink,
    RedisSink,
)
from observability.metrics import Metrics
from risk.kill_switch import KillSwitch
from strategies.baselines import BuyAndHold
from strategies.range_rule import RangeStrategy
from tests.helpers import PAIR, make_engine


class ClockFeed:
    """Each read advances simulated time by ``step`` seconds."""

    def __init__(self, prices, step=1800):
        self.name = "fake:pool"
        self.prices = list(prices)
        self.t = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.step = timedelta(seconds=step)
        self.fail = False

    def read(self):
        if self.fail:
            raise ConnectionError("rpc down")
        p = self.prices.pop(0) if len(self.prices) > 1 else self.prices[0]
        s = MarketState("fake", PAIR, self.t, p, liquidity=1e9)
        self.t += self.step
        return s


def make_runner(tmp_path, strategies, prices, kill=None):
    kill = kill or KillSwitch(tmp_path / "KILL")
    eng, mem = make_engine(strategies, kill=kill)
    eng.metrics = Metrics()
    feed = ClockFeed(prices)
    r = Runner(
        eng,
        [feed],
        kill,
        FeedMonitor(30),
        3600,
        mem,
        tmp_path / "state.json",
        "paper",
        "fake",
        poll_seconds=0.01,
    )
    return r, feed, eng, mem


def test_runner_trades_on_completed_candles_and_saves_state(tmp_path):
    r, feed, eng, _ = make_runner(tmp_path, [BuyAndHold("bh", PAIR)], [100] * 10)
    for _ in range(8):
        r.poll_once()
    assert eng.portfolio.books["bh"].trades == 1
    saved = json.loads((tmp_path / "state.json").read_text())
    assert saved["books"]["bh"]["trades"] == 1


def test_state_restore_after_restart(tmp_path):
    r, *_ = make_runner(tmp_path, [BuyAndHold("bh", PAIR)], [100] * 10)
    for _ in range(8):
        r.poll_once()
    eng2, _ = make_engine([BuyAndHold("bh", PAIR)])
    assert load_state(tmp_path / "state.json", eng2.portfolio, [])
    assert eng2.portfolio.books["bh"].position(PAIR) > 0
    assert not load_state(tmp_path / "missing.json", eng2.portfolio, [])


def test_range_state_survives_restart(tmp_path):
    r1 = RangeStrategy("r", PAIR, {"lower": 80, "upper": 120, "levels": 4})
    eng, _ = make_engine([r1])
    r1.state[0] = "held"
    save_state(tmp_path / "s.json", eng)
    r2 = RangeStrategy("r", PAIR, {"lower": 80, "upper": 120, "levels": 4})
    eng2, _ = make_engine([r2])
    load_state(tmp_path / "s.json", eng2.portfolio, [r2])
    assert r2.state[0] == "held"


def test_feed_errors_are_reported_and_loop_continues(tmp_path):
    r, feed, eng, mem = make_runner(tmp_path, [BuyAndHold("bh", PAIR)], [100])
    feed.fail = True
    r.poll_once()
    assert "rpc down" in mem.recent("feed_error")[0]["error"]


def test_stale_feed_alert(tmp_path):
    r, feed, eng, mem = make_runner(tmp_path, [], [100])
    now = [0.0]
    r.monitor = FeedMonitor(30, clock=lambda: now[0])
    r.monitor.register(feed.name)
    feed.fail = True
    now[0] = 31
    r.poll_once()
    assert mem.recent("feed_stale")[0]["feed"] == feed.name


def test_kill_switch_halts_running_loop_within_one_second(tmp_path):
    """BRD §7: kill switch activation <1s, even between candles."""
    grid = RangeStrategy("g", PAIR, {"lower": 50, "upper": 150, "levels": 4})
    kill = KillSwitch(tmp_path / "KILL")
    r, feed, eng, mem = make_runner(tmp_path, [grid], [100] * 6, kill)
    for _ in range(4):
        r.poll_once()
    assert eng.executor.open_orders()
    r.poll_seconds = 10  # main loop asleep: only the watcher can react
    t = threading.Thread(target=r.run, daemon=True)
    t.start()
    time.sleep(0.05)
    started = time.monotonic()
    KillSwitch(tmp_path / "KILL").trip("drill", "tester")  # as the CLI would
    while not eng.halted and time.monotonic() - started < 2:
        time.sleep(0.01)
    elapsed = time.monotonic() - started
    r.stop.set()
    t.join(2)
    assert eng.halted and elapsed < 1.0
    assert eng.executor.open_orders() == []
    assert mem.recent("halt")[0]["reason"] == "drill"


def test_dashboard_serves_page_and_state(tmp_path):
    r, *_ = make_runner(tmp_path, [BuyAndHold("bh", PAIR)], [100] * 5)
    for _ in range(4):
        r.poll_once()
    srv = dashboard.serve(r.state, "127.0.0.1", 0)
    base = f"http://127.0.0.1:{srv.server_port}"
    try:
        with urllib.request.urlopen(base + "/") as resp:
            assert b"Crypto Trading Bot" in resp.read()
        with urllib.request.urlopen(base + "/api/state") as resp:
            state = json.loads(resp.read())
        assert (
            state["mode"] == "paper" and "bh" in state["engine"]["portfolio"]["books"]
        )
        assert state["feeds"]["fake:pool"]["stale"] is False
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(base + "/nope")
    finally:
        srv.shutdown()


def test_json_logs_carry_trace_id():
    buf = io.StringIO()
    logs.setup("INFO", buf)
    with logs.new_trace("abc123"):
        LogSink().emit(Event("risk_reject", {"strategy": "s"}))
    line = json.loads(buf.getvalue().strip().splitlines()[-1])
    assert line["trace_id"] == "abc123" and line["level"] == "WARNING"
    assert line["strategy"] == "s"
    logging.getLogger().handlers.clear()


def test_composite_sink_survives_broken_sink():
    class Broken:
        def emit(self, e):
            raise RuntimeError("down")

    mem = MemorySink()
    CompositeSink(Broken(), mem).emit(Event("fill", {}))
    assert mem.recent("fill")


def test_redis_sink_publishes_per_kind():
    sent = []

    class FakeRedis:
        def publish(self, channel, payload):
            sent.append((channel, json.loads(payload)))

    RedisSink(FakeRedis()).emit(Event("halt", {"reason": "x"}))
    assert sent[0][0] == "ctb.halt" and sent[0][1]["reason"] == "x"


def test_metrics_record_engine_activity(tmp_path):
    r, feed, eng, _ = make_runner(tmp_path, [BuyAndHold("bh", PAIR)], [100] * 6)
    for _ in range(6):
        r.poll_once()
    reg = eng.metrics.registry
    assert (
        reg.get_sample_value("ctb_fills_total", {"strategy": "bh", "side": "BUY"}) == 1
    )
    assert reg.get_sample_value("ctb_feed_age_seconds", {"feed": "fake:pool"}) >= 0


def test_engine_main_refuses_without_rpc_or_with_kill(tmp_path, monkeypatch):
    cfg = tmp_path / "c.toml"
    cfg.write_text(
        f'state_dir = "{tmp_path.as_posix()}"\n[venue]\nkind="u"\nchain="base"\n'
        'chain_id=8453\nrpc_url_env="CTB_TEST_RPC"\n[[pairs]]\nname="WETH/USDC"\n'
    )
    monkeypatch.delenv("CTB_TEST_RPC", raising=False)
    assert engine_main.main(["paper", "--config", str(cfg)]) == 2
    KillSwitch(tmp_path / "KILL_SWITCH").trip("x")
    assert engine_main.main(["paper", "--config", str(cfg)]) == 2
    logging.getLogger().handlers.clear()
