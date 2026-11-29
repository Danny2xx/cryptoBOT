"""Performance statistics for backtest and paper reports (E3-US6, E5-US3)."""

import math
from datetime import datetime
from statistics import median
from typing import Any


def periods_per_year(timestamps: list[datetime]) -> float:
    if len(timestamps) < 2:
        return 365.0
    deltas = [
        (b - a).total_seconds() for a, b in zip(timestamps, timestamps[1:]) if b > a
    ]
    step = median(deltas) if deltas else 86400.0
    return 365 * 86400 / step


def returns(equity: list[float]) -> list[float]:
    return [b / a - 1 for a, b in zip(equity, equity[1:]) if a > 0]


def sharpe(equity: list[float], ppy: float) -> float:
    """Annualized Sharpe ratio, risk-free rate 0."""
    r = returns(equity)
    if len(r) < 2:
        return 0.0
    mean = sum(r) / len(r)
    var = sum((x - mean) ** 2 for x in r) / (len(r) - 1)
    sd = math.sqrt(var)
    return 0.0 if sd == 0 else mean / sd * math.sqrt(ppy)


def max_drawdown(equity: list[float]) -> float:
    peak, worst = -math.inf, 0.0
    for e in equity:
        peak = max(peak, e)
        if peak > 0:
            worst = max(worst, 1 - e / peak)
    return worst


def summarize(
    equity: list[float],
    timestamps: list[datetime],
    closed_trade_pnls: list[float],
    fills: int,
    fees: float,
    gas: float,
) -> dict[str, Any]:
    ppy = periods_per_year(timestamps)
    start, end = (equity[0], equity[-1]) if equity else (0.0, 0.0)
    total = end / start - 1 if start else 0.0
    years = len(equity) / ppy if ppy else 0
    ann = (1 + total) ** (1 / years) - 1 if years > 0 and total > -1 else 0.0
    wins = [p for p in closed_trade_pnls if p > 0]
    return {
        "start_equity": start,
        "end_equity": end,
        "total_return": total,
        "annual_return": ann,
        "sharpe": sharpe(equity, ppy),
        "max_drawdown": max_drawdown(equity),
        "win_rate": len(wins) / len(closed_trade_pnls) if closed_trade_pnls else 0.0,
        "closed_trades": len(closed_trade_pnls),
        "fills": fills,
        "fees": fees,
        "gas": gas,
    }
