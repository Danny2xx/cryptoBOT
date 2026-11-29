"""Historical candles for backtests: CSV load/save, a public-API fetcher, and a
synthetic generator for tests and demos.

CSV columns: timestamp (ISO-8601 UTC), open, high, low, close, volume
"""

import csv
import json
import math
import random
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from data.market_state import MarketState

FIELDS = ["timestamp", "open", "high", "low", "close", "volume"]


def load_csv(path: Path, venue: str, pair: str) -> list[MarketState]:
    out = []
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            ts = datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00"))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            out.append(
                MarketState(
                    venue=venue,
                    pair=pair,
                    timestamp=ts,
                    price=float(row["close"]),
                    open=float(row["open"]),
                    high=float(row["high"]),
                    low=float(row["low"]),
                    volume=float(row.get("volume") or 0.0),
                    source=f"csv:{Path(path).name}",
                )
            )
    out.sort(key=lambda s: s.timestamp)
    return out


def save_csv(path: Path, states: list[MarketState]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(FIELDS)
        for s in states:
            w.writerow(
                [s.timestamp.isoformat(), s.open, s.high, s.low, s.price, s.volume]
            )


def synthetic(
    n: int = 1000,
    start_price: float = 2000.0,
    drift: float = 0.0002,
    vol: float = 0.03,
    seed: int = 7,
    venue: str = "synthetic",
    pair: str = "WETH/USDC",
    start: datetime = datetime(2024, 1, 1, tzinfo=timezone.utc),
    step: timedelta = timedelta(days=1),
) -> list[MarketState]:
    """Geometric Brownian motion candles. Deterministic for a given seed."""
    rng = random.Random(seed)
    price, out = start_price, []
    for i in range(n):
        o = price
        c = o * math.exp(drift - vol**2 / 2 + vol * rng.gauss(0, 1))
        hi = max(o, c) * (1 + abs(rng.gauss(0, vol / 3)))
        lo = min(o, c) * (1 - abs(rng.gauss(0, vol / 3)))
        out.append(MarketState(venue, pair, start + i * step, c, o, hi, lo, 1000.0))
        price = c
    return out


def fetch_binance_klines(
    symbol: str = "ETHUSDC",
    interval: str = "1d",
    start: datetime = datetime(2022, 1, 1, tzinfo=timezone.utc),
    end: datetime | None = None,
    pair: str = "WETH/USDC",
) -> list[MarketState]:
    """Public Binance klines (no API key). Used as a liquid price proxy for history.

    DEX pool history is thinner and needs an indexer; for backtesting a strategy's
    *logic* a deep CEX price series of the same asset pair is the usual stand-in.
    """
    end = end or datetime.now(timezone.utc)
    out: list[MarketState] = []
    cursor = int(start.timestamp() * 1000)
    end_ms = int(end.timestamp() * 1000)
    while cursor < end_ms:
        url = (
            "https://api.binance.com/api/v3/klines"
            f"?symbol={symbol}&interval={interval}&startTime={cursor}"
            f"&endTime={end_ms}&limit=1000"
        )
        req = urllib.request.Request(url, headers={"User-Agent": "ctb-backtest"})
        with urllib.request.urlopen(req, timeout=20) as resp:  # nosec B310
            rows = json.loads(resp.read())
        if not rows:
            break
        for r in rows:
            close_time = int(r[6])
            if close_time > end_ms:  # skip the still-open candle
                continue
            out.append(
                MarketState(
                    venue="binance",
                    pair=pair,
                    timestamp=datetime.fromtimestamp(int(r[0]) / 1000, timezone.utc),
                    price=float(r[4]),
                    open=float(r[1]),
                    high=float(r[2]),
                    low=float(r[3]),
                    volume=float(r[5]),
                    source=f"binance:{symbol}:{interval}",
                )
            )
        cursor = int(rows[-1][0]) + 1
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse

    p = argparse.ArgumentParser(description="Download candles to CSV for backtests")
    p.add_argument("--symbol", default="ETHUSDC")
    p.add_argument("--pair", default="WETH/USDC")
    p.add_argument("--interval", default="1d")
    p.add_argument("--start", default="2022-01-01")
    p.add_argument("--out", type=Path, default=Path("runtime/history/ETHUSDC_1d.csv"))
    a = p.parse_args(argv)
    start = datetime.fromisoformat(a.start).replace(tzinfo=timezone.utc)
    states = fetch_binance_klines(a.symbol, a.interval, start, pair=a.pair)
    save_csv(a.out, states)
    print(f"wrote {len(states)} candles to {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
