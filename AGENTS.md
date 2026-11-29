# AGENTS.md

Working notes for anyone (person or coding agent) changing this repo. The plan of
record is [`BRD - Crypto Trading Bot.md`](BRD%20-%20Crypto%20Trading%20Bot.md).

## Current decisions

| Topic | State | Where |
|---|---|---|
| Venue / chain / pairs (Epic 0) | **Pending gate.** Dev default: Uniswap v3 on Base, WETH/USDC 0.05% | [ADR 0004](docs/decisions/0004-dev-default-venue.md), [selection report](docs/epic0-venue-pair-selection.md) |
| Event bus / data store | Redis + TimescaleDB | [ADR 0001](docs/decisions/0001-event-bus-and-datastore.md) |
| Engine, fill model, risk | One engine for all modes; next-bar fills | [ADR 0003](docs/decisions/0003-engine-fill-model-and-risk.md) |
| Live capital cap | **Not approved.** `risk.capital_cap` is a placeholder | `config/default.toml` |
| Risk parameters | **Placeholders**, waiting for Bishal | `config/default.toml [risk]` |

## Rules that must not be broken

- No order reaches a venue except through `Engine.submit` → `RiskManager.check`.
- Live execution needs a `LiveAuthorization` (from `execution/live_gate.py`). Don't
  add another way to construct `UniswapV3Executor`.
- Token approvals are exact amounts. Never `2**256-1`.
- Keys come from the environment only. Never log, print or store them.
- Fills must not use the bar that produced the signal (no look-ahead).
- Before any mainnet swap: `tools/fork_test.py` passes and the witnessed drill in
  `docs/kill-switch-test.md` is signed off.

## Checks before pushing

```bash
black --check . && flake8 . && mypy . && pytest --cov=. --cov-fail-under=80
```

## Layout

`data/` feeds and history · `strategies/` plugins · `engine/` orchestration and
runner · `risk/` limits and kill switch · `execution/` paper and DEX executors ·
`backtest/` replay and reports · `observability/` logs, metrics, dashboard ·
`ml/` model, training, serving · `tools/` Epic 0 scan and fork test ·
`infra/` Docker and Prometheus.
