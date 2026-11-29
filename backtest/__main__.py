"""Run every configured strategy plus baselines over history and write a report.

python -m data.history                      # download ETH/USDC daily candles once
python -m backtest                          # uses [backtest] in config/default.toml
python -m backtest --synthetic              # no download needed (demo / CI)
python -m backtest --data my.csv --out reports/my-run
"""

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

from backtest import report
from backtest.runner import run_all, sensitivity
from data import history
from engine import settings


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Backtest configured strategies")
    p.add_argument("--config", type=Path, default=settings.DEFAULT_CONFIG)
    p.add_argument("--data", type=Path, help="CSV of candles (overrides config)")
    p.add_argument("--synthetic", action="store_true", help="use generated prices")
    p.add_argument("--out", type=Path, help="output folder (default reports/<stamp>)")
    p.add_argument("--no-sensitivity", action="store_true")
    a = p.parse_args(argv)

    cfg = settings.load(a.config)
    bt = cfg.get("backtest", {})
    specs = cfg.get("strategies", [])
    pair = specs[0]["pair"] if specs else "WETH/USDC"
    if a.synthetic:
        states = history.synthetic(n=1500, pair=pair)
        source = "synthetic GBM prices (seed 7) - for plumbing checks, not findings"
    else:
        path = a.data or settings.ROOT / bt.get("data", "")
        if not path.exists():
            print(
                f"No data at {path}. Run `python -m data.history` or use --synthetic."
            )
            return 1
        states = history.load_csv(path, bt.get("venue", "csv"), pair)
        source = f"{path.name} ({states[0].source})"

    paper = settings.paper_config(cfg)
    initial = float(bt.get("initial_cash", 10_000))
    results = run_all(specs, states, initial_cash=initial, paper=paper)

    sections = []
    if not a.no_sensitivity:
        for name, grid in bt.get("sensitivity", {}).items():
            spec = next((s for s in specs if s["name"] == name), None)
            if spec:
                rows = sensitivity(
                    spec, grid, states, initial_cash=initial, paper=paper
                )
                for r in rows:
                    for k in grid:
                        if isinstance(r[k], list):
                            r[k] = "; ".join(
                                ",".join(f"{kk}={vv}" for kk, vv in rule.items())
                                for rule in r[k]
                            )
                sections.append(report.sensitivity_md(name, rows, list(grid)))

    first, last = states[0].timestamp.date(), states[-1].timestamp.date()
    fastest = min(r.events_per_sec for r in results)
    notes = [
        f"Data: {source}, {len(states)} bars, {first} to {last}.",
        f"Starting capital per strategy: {initial:,.0f} {states[0].quote}.",
        f"Fill model: next-bar open, {paper.fee_bps} bps fee, "
        f"{paper.slippage_bps} bps slippage, {paper.gas_per_tx} gas per fill.",
        "The ML strategy trains walk-forward on past bars only; no future data.",
        "Risk limits are unconstrained in backtests (cash and no-shorting only).",
        f"Replay speed: slowest strategy {fastest:,.0f} events/sec (NFR: >1000).",
        "Past performance on this data does not predict live results.",
    ]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    out = a.out or settings.ROOT / "reports" / stamp
    md = report.write(out, results, "Backtest report", notes, sections)
    print(report.metrics_table_md(results))
    print(f"\nReport: {md}\n        {out / 'report.html'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
