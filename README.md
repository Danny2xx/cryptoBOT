# Crypto Trading Bot — R&D Prototype

Multi-venue (DeFi-first) crypto trading bot, built as an R&D prototype for Blockchain Advisors'
Summer Internship 2026. **Goal: learning and a reusable platform — not profit.** All live trading
is incidental, hard-capped, and gated behind explicit risk controls.

See [`BRD - Crypto Trading Bot.md`](BRD%20-%20Crypto%20Trading%20Bot.md) for the full business
requirements, [`TODO.md`](TODO.md) for the live task checklist, and
[`docs/decisions/`](docs/decisions/) for architecture decision records.

## Module boundaries

| Folder | Responsibility |
|--------|-----------------|
| `data/` | Market data ingestion — CCXT/websocket and web3/RPC clients, normalization into the shared `MarketState` format, persistence to TimescaleDB. |
| `engine/` | Strategy engine — orchestration, lifecycle, state management. Loads strategy plugins and feeds them market state. |
| `execution/` | Execution layer — abstracts venue differences (DEX on-chain swaps today, CEX REST/WS as stretch), routes orders through the risk manager. |
| `risk/` | Risk manager — position/portfolio limits, max drawdown, exposure caps, global kill switch, pre-trade checks. |
| `strategies/` | Pluggable strategy implementations (rule-based, TA-signal, ML) behind a common interface. |
| `backtest/` | Backtesting harness (replays historical data through live strategy code) and paper-trading simulator. |
| `observability/` | Structured logging, metrics, and the dashboard. |
| `infra/` | Dockerfiles and deployment configuration. |
| `tests/` | Unit and integration tests. |
| `docs/decisions/` | Architecture decision records (ADRs) — one file per significant decision. |

## What works today: MA200 paper bot

A first end-to-end strategy, already split across the BRD modules. It trades **paper only**
(Alpaca paper account) and is an interim harness until the Epic 0 venue and the DEX path
(Epic 2) land. See [ADR 0002](docs/decisions/0002-interim-ma200-paper-bot.md).

**Rules:** buy when the daily BTC close is ≥1% above the 200-day SMA, exit when it closes ≥3%
below, hold in between, never short. Position size is 10% of equity.

| File | BRD module / story |
|------|--------------------|
| `strategies/ma200_trend.py` | TA-signal strategy (E3-US3, MA filter) |
| `strategies/pine/btc_200ma.pine` | Same rules as a TradingView backtest (Pine v6) |
| `risk/pre_trade.py` | Pre-trade checks: cash, pending orders, daily loss limit, pause (E4-US4 subset) |
| `execution/alpaca_paper.py` | Paper-only broker adapter; no way to build a live client |
| `engine/config.py` | Strategy and risk parameters, credential loading |
| `engine/paper_bot.py` | One daily run: data → signal → risk → order, dry-run by default |
| `observability/journal.py` | SQLite journal of every run (`runtime/journal.db`) |
| `observability/status.py` | Health, last run, recent decisions |

```bash
python -m engine.paper_bot               # dry run: logs what it would do, submits nothing
python -m engine.paper_bot --submit      # asks you to type YES, then sends a paper order
python -m observability.status           # health, last run, recent history
```

Put Alpaca **paper** keys in `.env` (see `.env.example`). Before any order the bot checks data
freshness, existing position, pending orders, cash, the daily loss limit (blocks new buys at −2%
vs. yesterday's equity) and duplicates (same bar + side is never submitted twice).

**Pause:** create an empty `PAUSE` file in the repo root. While it exists, no orders are placed.

**TradingView backtest:** chart `BTCUSD` 1D → Pine Editor → paste
`strategies/pine/btc_200ma.pine` → Add to chart → Strategy Tester. Keep the last year or two out
of any tuning as an untouched test period. Alpaca's daily candles may not close at the same time
as TradingView's, so signals near the bands can differ by a day.

## Getting started

Requires [Docker Desktop](https://www.docker.com/products/docker-desktop/) (includes Docker
Compose).

```bash
cp .env.example .env   # fill in real values — never commit .env
docker compose up -d
docker compose logs -f app
```

You should see `Redis OK` and `Postgres OK` from the app container — that confirms the skeleton
stack is wired up correctly.

## Development

```bash
pip install -r requirements.txt -r requirements-dev.txt
pre-commit install
```

CI (GitHub Actions) runs `black`, `flake8`, `mypy`, and `pytest` on every PR — see
[`.github/workflows/ci.yml`](.github/workflows/ci.yml).
