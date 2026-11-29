# Crypto Trading Bot — R&D Prototype

Multi-venue (DeFi-first) crypto trading bot, built as an R&D prototype for Blockchain Advisors'
Summer Internship 2026. **Goal: learning and a reusable platform, not profit.** All live trading
is incidental, hard-capped, and gated behind explicit risk controls.

- Plan of record: [`BRD - Crypto Trading Bot.md`](BRD%20-%20Crypto%20Trading%20Bot.md)
- Status per story: [`TODO.md`](TODO.md)
- Decisions: [`docs/decisions/`](docs/decisions/) · working rules: [`AGENTS.md`](AGENTS.md)
- Epic 0 draft: [`docs/epic0-venue-pair-selection.md`](docs/epic0-venue-pair-selection.md)
- Latest backtest: [`docs/reports/2026-11-29-backtest/report.md`](docs/reports/2026-11-29-backtest/report.md)

> **Venue status:** Epic 0 has not been approved. The code runs against Uniswap v3 on Base
> (WETH/USDC 0.05%), the top-scoring candidate, as a development default
> ([ADR 0004](docs/decisions/0004-dev-default-venue.md)). **Live trading is built but switched
> off.** It needs the Epic 4 sign-offs listed in [`TODO.md`](TODO.md).

## How it fits together

```
 pool reads (RPC) ──► candles ──┐                      ┌──► PaperSimulator   (paper / backtest)
 CSV history ───────────────────┼──► Engine ──► Risk ──┤
                                │     │  ▲             └──► UniswapV3Executor (live, gated)
              strategies ◄──────┘     │  └── kill switch (file, watched every 0.25s)
   range · TA · ML · baselines        ▼
                         events ──► JSON logs · dashboard · Redis · TimescaleDB · Prometheus
```

Backtest, paper and live mode all use the same engine, strategies and risk manager. Only the
event source and the executor change ([ADR 0003](docs/decisions/0003-engine-fill-model-and-risk.md)).

## Module boundaries

| Folder | Responsibility |
|--------|----------------|
| `data/` | `MarketState` type; Uniswap v3 pool reader (RPC); candle aggregation; feed health; history download; TimescaleDB store |
| `strategies/` | Common interface (`base.py`); rule-based range grid; composable TA (MA cross, RSI, Bollinger, MA band); ML signal; buy-and-hold and no-op baselines |
| `engine/` | `Engine` (orchestration); per-strategy books and P&L; always-on runner; startup reconciliation; config loading |
| `risk/` | Pre-trade limits (position, exposure, capital cap, drawdown, daily loss, no shorting); global kill switch |
| `execution/` | Executor interface; paper simulator (fees, slippage, AMM price impact); live Uniswap v3 executor; live-mode gate |
| `backtest/` | Replay through the same engine; Sharpe, drawdown and win rate; reports with equity curves and parameter sensitivity |
| `observability/` | JSON logs with trace IDs; event sinks; Prometheus metrics; browser dashboard |
| `ml/` | Features and logistic model; offline training with a held-out test period; REST model server |
| `tools/` | Epic 0 venue data scan; Anvil fork test for the live executor |
| `infra/` | Dockerfile, Prometheus config |
| `config/` | `default.toml`: venue, pairs, risk limits, strategies |

## Quick start (no Docker needed)

```bash
python -m venv .venv && .venv\Scripts\activate          # Windows; use bin/activate elsewhere
pip install -r requirements.txt -r requirements-dev.txt

python -m data.history                 # download ETH/USDC daily candles (public, no key)
python -m backtest                     # all strategies + baselines -> reports/<timestamp>/
set RPC_URL=https://mainnet.base.org   # PowerShell: $env:RPC_URL="https://mainnet.base.org"
python -m engine.main paper            # live Base pool data, simulated fills
```

Paper mode serves a dashboard at http://127.0.0.1:8080 (positions, per-strategy P&L,
signals, fills, risk rejects, feed health) and Prometheus metrics at :9100.

## Commands

| Command | What it does |
|---|---|
| `python -m backtest [--synthetic] [--data f.csv]` | Backtest report vs. baselines (E3-US5/6, E5-US3) |
| `python -m engine.main paper` | Paper trading on live DEX data (E2-US3) |
| `python -m engine.main live --operator <id>` | Live swaps. Needs `LIVE_ENABLED=true`, a typed phrase, a capped hot wallet, and a reconciliation pass (E4) |
| `python -m risk.kill_switch on --reason "..." --operator <id>` | Global halt: stops strategies, cancels open orders, under 1s (E4-US3) |
| `python -m risk.kill_switch off` / `status` | Clear / inspect the kill switch |
| `python -m ml.train --data runtime/history/ETHUSDC_1d.csv` | Train the ML model with a held-out test period |
| `python -m ml.server` | Serve the model over REST (E6-US1) |
| `python -m tools.venue_scan` | Refresh Epic 0 data (volumes, pool depth, gas) |
| `python -m tools.fork_test` | Live-executor swap test on a local Anvil fork |
| `python -m engine.main` | Connectivity check for Redis + TimescaleDB (Docker default) |

## Docker

```bash
cp .env.example .env                                  # never commit .env
docker compose up -d                                  # TimescaleDB + Redis + connectivity check
docker compose logs -f app                            # expect "Redis OK" and "Postgres OK"
docker compose --profile paper up -d                  # paper trading + dashboard on :8080
docker compose --profile observability up -d          # Prometheus :9090, Grafana :3000
docker compose --profile ml up -d                     # model server :8500
```

Ticks, candles and every engine event are written to TimescaleDB when it is
reachable. Events are also published on Redis channels `ctb.<kind>`. Trading never
depends on either of them being up.

## Strategies

Configured in `config/default.toml`. Each gets its own capital allocation and book.

| Name | Type | BRD story | Idea |
|---|---|---|---|
| `range_grid` | rule-based | E3-US2 | Staged limit buys across ±20% of the starting price; sell each tranche one step higher |
| `ta_ma_cross` | TA | E3-US3 | 20/50 MA cross with an RSI filter |
| `ta_ma200_band` | TA | E3-US3 | The original 200-day MA band paper bot, ported onto the common interface |
| `ml_logit` | ML | E3-US4 | Logistic model on returns, volatility, z-score and RSI; walk-forward retraining |
| baselines | — | E3-US6 | Buy-and-hold and no-op, added to every report |

New strategy: subclass `strategies.base.Strategy`, implement `receive`, register it in
`strategies/registry.py`, and add it to the config. See the template in `strategies/base.py`.

## Legacy: Alpaca MA200 paper bot

The first bot (BTC 200-day MA, Alpaca **paper** account) still works on its own:
`python -m engine.paper_bot` (dry run), `--submit` (asks for `YES`), and
`python -m observability.status`. It uses Alpaca paper keys in `.env` and a `PAUSE` file to
stop orders. Its rules now also run on the main engine as `ta_ma200_band`
([ADR 0002](docs/decisions/0002-interim-ma200-paper-bot.md)). TradingView version:
`strategies/pine/btc_200ma.pine`.

## Development

```bash
pre-commit install          # black, flake8, gitleaks (blocks committed secrets)
black --check . && flake8 . && mypy . && pytest --cov=. --cov-fail-under=80
```

CI (GitHub Actions) runs the same checks on every PR, with coverage at 80% or more
([`.github/workflows/ci.yml`](.github/workflows/ci.yml)).
