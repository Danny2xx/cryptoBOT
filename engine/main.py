"""Entry point.

    python -m engine.main                 # connectivity check (Docker default, E1-US2)
    python -m engine.main paper           # live DEX data, simulated fills (E2-US3)
    python -m engine.main live --operator daniel   # real swaps; gated (E4-US1)

Paper and live mode need RPC_URL (see .env.example). Dashboard on :8080,
Prometheus metrics on :9100, kill switch: ``python -m risk.kill_switch on``.
"""

import argparse
import logging
import os
import sys
from pathlib import Path
from typing import Any

from engine import settings

log = logging.getLogger("ctb.main")

INTERVALS = {60: "1m", 300: "5m", 900: "15m", 3600: "1h", 14400: "4h", 86400: "1d"}


def check_redis() -> None:
    import redis

    client = redis.Redis(
        host=os.environ["REDIS_HOST"], port=int(os.environ["REDIS_PORT"])
    )
    client.ping()
    print("Redis OK")


def check_postgres() -> None:
    from data.store import connect_from_env

    conn = connect_from_env()
    conn.close()
    print("Postgres OK")


def _optional_sinks() -> tuple[list[Any], Any]:
    """Redis bus and TimescaleDB store if reachable; trading never depends on them."""
    from observability.events import RedisSink

    sinks: list[Any] = []
    store = None
    if os.environ.get("REDIS_HOST"):
        try:
            import redis

            r = redis.Redis(
                host=os.environ["REDIS_HOST"],
                port=int(os.environ.get("REDIS_PORT", 6379)),
                socket_timeout=2,
            )
            r.ping()
            sinks.append(RedisSink(r))
        except Exception as e:
            log.warning("redis unavailable, event bus disabled: %r", e)
    if os.environ.get("POSTGRES_USER"):
        try:
            from data.store import TimescaleStore, connect_from_env

            store = TimescaleStore(connect_from_env())
            sinks.append(store)
        except Exception as e:
            log.warning("timescaledb unavailable, persistence disabled: %r", e)
    return sinks, store


def _warmup(cfg: dict[str, Any], strategies: list[Any], bar_seconds: int) -> None:
    runner_cfg = cfg.get("runner", {})
    symbol = runner_cfg.get("warmup_symbol")
    needy = [s for s in strategies if s.needs_warmup]
    if not symbol or not needy:
        return
    from datetime import datetime, timedelta, timezone

    from data.history import fetch_binance_klines

    n = int(runner_cfg.get("warmup_bars", 300))
    interval = INTERVALS.get(bar_seconds)
    if interval is None:
        log.warning("no warmup source for bar_seconds=%s", bar_seconds)
        return
    start = datetime.now(timezone.utc) - timedelta(seconds=bar_seconds * (n + 2))
    try:
        history = fetch_binance_klines(symbol, interval, start, pair=needy[0].pair)
    except Exception as e:
        log.warning("warmup download failed (%r); strategies will warm up live", e)
        return
    for s in needy:
        for st in history:
            if st.pair == s.pair:
                s.warmup(st)
    log.info("warmed up %d strategies on %d bars", len(needy), len(history))


def run(mode: str, config: Path, operator: str | None) -> int:
    from data.feed_health import FeedMonitor
    from data.uniswap_v3 import UniswapV3PoolFeed
    from engine.core import Engine
    from engine.reconcile import expected_balances, reconcile
    from engine.runner import Runner, load_state
    from execution.paper import PaperSimulator
    from observability import dashboard, logs
    from observability.events import CompositeSink, LogSink, MemorySink
    from observability.metrics import Metrics
    from risk.kill_switch import KillSwitch
    from risk.manager import RiskManager

    logs.setup(os.environ.get("LOG_LEVEL", "INFO"))
    cfg = settings.load(config)
    venue_cfg = cfg["venue"]
    sdir = settings.state_dir(cfg)
    kill = KillSwitch(sdir / "KILL_SWITCH")
    if kill.active():
        log.error(
            "kill switch is active (%s). Clear it first: "
            "python -m risk.kill_switch off",
            kill.reason(),
        )
        return 2

    rpc = os.environ.get(venue_cfg.get("rpc_url_env", "RPC_URL"), "")
    if not rpc:
        log.error(
            "set %s to an RPC endpoint for %s",
            venue_cfg.get("rpc_url_env"),
            venue_cfg["chain"],
        )
        return 2
    from web3 import Web3

    w3 = Web3(Web3.HTTPProvider(rpc, request_kwargs={"timeout": 10}))
    chain_id = w3.eth.chain_id
    if chain_id != int(venue_cfg["chain_id"]):
        log.error("RPC is chain %s, config expects %s", chain_id, venue_cfg["chain_id"])
        return 2
    venue = f"{venue_cfg['kind']}:{venue_cfg['chain']}"
    feeds = [UniswapV3PoolFeed(w3, p, venue) for p in cfg["pairs"]]
    for f in feeds:
        f.verify()

    memory = MemorySink()
    extra, store = _optional_sinks()
    events = CompositeSink(LogSink(), memory, *extra)
    metrics = Metrics()
    strategies = settings.strategies(cfg)
    portfolio = settings.portfolio(cfg)
    state_path = sdir / f"state_{mode}.json"
    if load_state(state_path, portfolio, strategies):
        log.info("restored state from %s", state_path)

    quote = cfg["pairs"][0]["name"].split("/")[1]
    bases = {p["name"].split("/")[0] for p in cfg["pairs"]}
    expected = expected_balances(portfolio, quote)
    executor: Any
    if mode == "paper":
        executor = PaperSimulator(
            settings.paper_config(cfg), f"paper:{venue}", expected
        )
    else:
        from execution.live_gate import LiveNotAuthorized, authorize_live
        from execution.uniswap_v3 import LiveLimits, UniswapV3Executor

        try:
            auth = authorize_live(os.environ, operator, input, events)
        except LiveNotAuthorized as e:
            log.error("live mode refused: %s", e)
            return 2
        limits = LiveLimits.from_dict(cfg.get("live", {}))
        executor = UniswapV3Executor(w3, venue_cfg, cfg["pairs"], limits, auth)
        prices = {f.cfg["name"]: f.read().price for f in feeds}
        value = executor.wallet_value(prices)
        if value > limits.max_wallet_quote:
            log.error(
                "hot wallet holds %.2f %s > cap %.2f; move funds out first",
                value,
                quote,
                limits.max_wallet_quote,
            )
            return 2
        problems = reconcile(expected, executor.balances(), quote, bases)
        if problems:
            from observability.events import Event

            events.emit(Event("reconcile_mismatch", {"problems": problems}))
            log.error("state does not match the wallet; not trading: %s", problems)
            return 2

    risk = RiskManager(settings.risk_limits(cfg), kill)
    engine = Engine(strategies, portfolio, executor, risk, events, metrics)
    runner_cfg = cfg.get("runner", {})
    bar_seconds = int(runner_cfg.get("bar_seconds", 3600))
    _warmup(cfg, strategies, bar_seconds)

    runner = Runner(
        engine,
        feeds,
        kill,
        FeedMonitor(float(cfg.get("feed_stale_seconds", 30))),
        bar_seconds,
        memory,
        state_path,
        mode,
        venue,
        store,
        float(venue_cfg.get("poll_seconds", 5)),
    )
    metrics.serve(int(cfg.get("metrics_port", 9100)))
    host = os.environ.get("DASHBOARD_HOST", "127.0.0.1")
    port = int(cfg.get("dashboard_port", 8080))
    dashboard.serve(runner.state, host, port)
    log.info("dashboard http://%s:%s  metrics :%s", host, port, cfg.get("metrics_port"))
    import signal

    # docker stop sends SIGTERM: finish the current step, save state, exit cleanly.
    signal.signal(signal.SIGTERM, lambda *_: runner.stop.set())
    try:
        runner.run()
    except KeyboardInterrupt:
        runner.stop.set()
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Crypto trading bot engine")
    p.add_argument(
        "mode", nargs="?", default="check", choices=["check", "paper", "live"]
    )
    p.add_argument("--config", type=Path, default=settings.DEFAULT_CONFIG)
    p.add_argument("--operator", help="operator ID (required for live)")
    a = p.parse_args(argv)
    if a.mode == "check":
        check_redis()
        check_postgres()
        return 0
    return run(a.mode, a.config, a.operator)


if __name__ == "__main__":
    sys.exit(main())
