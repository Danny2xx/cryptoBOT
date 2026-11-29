"""Always-on paper/live loop around the Engine.

Threads:
    main loop      poll every feed -> store tick -> candle aggregator -> engine
    kill watcher   checks the kill-switch file every 0.25s and halts the engine
                   immediately, even mid-candle (BRD NFR: <1s activation)
    dashboard      read-only HTTP view of ``Runner.state()``
State (books, peak equity, strategy state) is saved to ``state_<mode>.json`` after
every candle so a restart resumes where it left off; live mode then reconciles that
state against the wallet before trading (engine/reconcile.py).
"""

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol, Sequence

from data.candles import CandleAggregator
from data.feed_health import FeedMonitor
from data.market_state import MarketState
from engine.core import Engine
from engine.portfolio import Book, Portfolio
from observability.events import Event, MemorySink
from risk.kill_switch import KillSwitch
from strategies.base import Strategy


class Feed(Protocol):
    name: str

    def read(self) -> MarketState: ...


def save_state(path: Path, engine: Engine) -> None:
    data = {
        "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "peak_equity": engine.portfolio.peak_equity,
        "books": {k: b.snapshot() for k, b in engine.portfolio.books.items()},
        "strategies": {k: s.get_state() for k, s in engine.strategies.items()},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, default=str))
    tmp.replace(path)  # atomic: a crash mid-write never corrupts the state file


def load_state(path: Path, portfolio: Portfolio, strategies: list[Strategy]) -> bool:
    """Restore books and strategy state for strategies still in the config."""
    if not path.exists():
        return False
    data = json.loads(path.read_text())
    for name, snap in data.get("books", {}).items():
        if name in portfolio.books:
            portfolio.books[name] = Book.from_snapshot(snap)
    portfolio.peak_equity = max(portfolio.equity(), data.get("peak_equity", 0.0))
    for s in strategies:
        if s.name in data.get("strategies", {}):
            s.set_state(data["strategies"][s.name])
    return True


class Runner:
    def __init__(
        self,
        engine: Engine,
        feeds: Sequence[Feed],
        kill: KillSwitch,
        monitor: FeedMonitor,
        bar_seconds: int,
        memory: MemorySink,
        state_path: Path,
        mode: str,
        venue: str,
        store: Any = None,
        poll_seconds: float = 5.0,
    ):
        self.engine = engine
        self.feeds = list(feeds)
        self.kill = kill
        self.monitor = monitor
        self.candles = CandleAggregator(bar_seconds)
        self.bar_seconds = bar_seconds
        self.memory = memory
        self.state_path = state_path
        self.mode = mode
        self.venue = venue
        self.store = store
        self.poll_seconds = poll_seconds
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.last_tick: dict[str, MarketState] = {}
        for f in feeds:
            monitor.register(f.name)

    def emit(self, kind: str, **data: Any) -> None:
        self.engine.events.emit(Event(kind, data))

    def poll_once(self) -> None:
        for feed in self.feeds:
            try:
                tick = feed.read()
            except Exception as e:  # RPC hiccup: report, keep polling
                self.emit("feed_error", feed=feed.name, error=repr(e))
                continue
            self.monitor.update(feed.name)
            self.last_tick[tick.pair] = tick
            if self.store:
                self._store("write_tick", tick)
            candle = self.candles.add(tick)
            if candle is not None:
                with self.lock:
                    self.engine.on_market_state(candle)
                    save_state(self.state_path, self.engine)
                if self.store:
                    self._store("write_candle", candle, self.bar_seconds)
        newly, recovered = self.monitor.check()
        for f in newly:
            self.emit("feed_stale", feed=f, age_seconds=round(self.monitor.age(f), 1))
        for f in recovered:
            self.emit("feed_recovered", feed=f)
        metrics = self.engine.metrics
        if metrics:
            for f, age in self.monitor.ages().items():
                metrics.feed_age.labels(f).set(age)

    def _store(self, method: str, *args: Any) -> None:
        try:
            getattr(self.store, method)(*args)
        except Exception as e:
            self.emit("store_error", error=repr(e))

    def watch_kill_switch(self) -> None:
        while not self.stop.wait(0.25):
            if self.kill.active() and not self.engine.halted:
                with self.lock:
                    self.engine.check_kill_switch()
                    save_state(self.state_path, self.engine)

    def run(self) -> None:
        threading.Thread(target=self.watch_kill_switch, daemon=True).start()
        self.emit("runner_started", mode=self.mode, venue=self.venue)
        try:
            while not self.stop.is_set():
                self.poll_once()
                self.stop.wait(self.poll_seconds)
        finally:
            with self.lock:
                save_state(self.state_path, self.engine)
            self.emit("runner_stopped", mode=self.mode)

    def state(self) -> dict[str, Any]:
        with self.lock:
            snap = self.engine.snapshot()
        for pair, t in self.last_tick.items():
            snap["prices"][pair] = t.price
        fills = self.memory.recent("fill", 25)
        signals = sorted(
            self.memory.recent("signal", 25)
            + self.memory.recent("risk_reject", 25)
            + self.memory.recent("strategy_error", 10)
            + self.memory.recent("order_error", 10),
            key=lambda e: e["ts"],
            reverse=True,
        )[:30]
        return {
            "mode": self.mode,
            "venue": self.venue,
            "kill_switch": self.kill.info() if self.kill.active() else None,
            "engine": snap,
            "fills": fills,
            "signals": signals,
            "feeds": self.monitor.snapshot(),
            "halts": self.memory.recent("halt", 5),
        }
