# TODO: status against BRD v1.2

Updated 29 Nov 2026. `[x]` = built and tested in this repo. `[ ]` = still open.
**(people)** = needs a person, approval or money; code can't close it.

## Epic 0: Venue and pair selection
- [x] E0-US1 Weighted scoring framework (`docs/epic0-venue-pair-selection.md`)
- [x] E0-US2 Six candidates scored with current data (`python -m tools.venue_scan`, 29 Nov 2026)
- [x] E0-US3 Starting pairs proposed: WETH/USDC 0.05% (strategies), USDC/USDT 0.01% (live validation)
- [ ] E0-US4 **(people)** Bishal reviews the judgment scores; sponsor approves at the gate;
      record in Jira and `AGENTS.md`; set ADR 0004 to Decided. Re-run the scan first if the data is
      over 2 weeks old.

## Epic 1: Foundation
- [x] E1-US1 Module folders + README boundaries
- [x] E1-US2 `docker compose up`: TimescaleDB + Redis + app (plus `paper`, `ml`, `observability` profiles)
- [x] E1-US3 `.env.example`, `.gitignore`, gitleaks pre-commit hook
- [x] E1-US4 CI: black, flake8, mypy, pytest with `--cov-fail-under=80` (core modules 92–99%)

## Epic 2: Market data and paper trading
- [x] E2-US1 Uniswap v3 pool state over RPC → `MarketState` → TimescaleDB (checked on Base mainnet)
- [ ] E2-US2 *(stretch)* CEX feed. Not started; DeFi path came first, as the BRD says
- [x] E2-US3 Paper simulator: next-bar fills, fees, slippage, AMM price impact, internal P&L
- [x] E2-US4 Feed health: last update per feed, alert after 30s, dashboard + metric

## Epic 3: Strategies and backtesting
- [x] E3-US1 Common interface `receive(market_state) -> Optional[Orders]` + template
- [x] E3-US2 Rule-based range grid (staged limit orders, config-driven)
- [x] E3-US3 TA: composable MA cross / RSI / Bollinger / MA band rules
- [x] E3-US4 ML: model → orders through the risk manager, walk-forward, held-out evaluation
- [x] E3-US5 Backtester runs the same strategy classes; fees and slippage modelled; per-strategy reports
- [x] E3-US6 Buy-and-hold and no-op baselines; Sharpe, max drawdown, win rate

## Epic 4: Risk and first live trades
- [x] E4-US1 `LIVE_ENABLED` + operator ID + typed phrase, logged with timestamp and operator
- [x] E4-US2 Hard capital cap in code (resting orders included)
- [x] E4-US3 Global kill switch: under 1s (tested), cancels open orders, logs a halt event
- [x] E4-US4 Pre-trade checks: position size, exposure, drawdown (auto-trips kill), daily loss
- [x] E4-US5 Key from env only; wallet balance cap; slippage and gas bounds; exact approvals only
- [x] E4-US6 Reconciliation on startup; state survives restart
- [ ] **(people)** Bishal's risk parameters replace the placeholders in `config/default.toml [risk]`
- [ ] **(people)** Sponsor approves the live capital cap (`risk.capital_cap`, `live.max_wallet_quote`)
- [ ] Install Foundry and pass `python -m tools.fork_test` against an Anvil fork of Base
- [ ] **(people)** Witnessed kill-switch drill, two or more people (`docs/kill-switch-test.md`)
- [ ] **(people)** Risk-control audit (code review + tests) before live (BRD §9)
- [ ] **(people)** Fund a dedicated hot wallet under the cap; first $5–10 USDC/USDT validation trade

## Epic 5: Observability and reporting
- [x] E5-US1 Browser dashboard: positions, per-strategy + aggregate P&L, fills, signals, auto-refresh 2s
- [x] E5-US2 JSON logs with trace IDs; Prometheus metrics (latency, errors, drawdown, feed age);
      Prometheus + Grafana compose profile
- [x] E5-US2 Alert rules (`infra/alerts.yml`): stale feed, halt, drawdown, error rate, engine down
- [ ] E5-US2 Notification channel: add Alertmanager → email/Slack (rules only fire in the Prometheus UI today)
- [x] E5-US3 Report per strategy: equity curve, trade log, Sharpe, drawdown, baselines,
      parameter sensitivity (`docs/reports/2026-11-29-backtest/`)
- [ ] E5-US3 Paper-trading report after a multi-week paper run (same report format)
- [ ] E5-US4 **(people)** Final findings document. Engineering input in `docs/findings-input.md`

## Epic 6: ML serving
- [x] E6-US1 Model server as a separate process / container, REST interface
- [x] E6-US2 ML strategy uses the same interface and risk manager (tested)

## Legacy: MA200 paper bot (ADR 0002)
- [x] Moved into the BRD modules; rules ported onto the main engine as `ta_ma200_band`

## Ongoing
- [ ] Weekly written status update in Team 1 - CTB
- [ ] New significant decisions → `docs/decisions/NNNN-*.md`
- [ ] Re-run `python -m tools.venue_scan` before any venue decision
