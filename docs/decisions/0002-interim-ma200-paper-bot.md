# 0002 — Interim MA200 paper bot on Alpaca (paper only)

**Status:** Decided
**Date:** 2026-11-29
**Owner:** Daniel Iyalekhue
**Related:** BRD v1.2 §5 (Scope), E2-US3, E3-US3, E4-US4, E4-US6

## Context

A standalone BTC 200-day moving-average trend bot was built outside this repo. It had a working
strategy, pre-trade risk checks, a run journal and tests, wired to an Alpaca **paper** account.
The BRD is the plan of record for this repo, so the bot is merged into the BRD module layout
instead of living as a separate project.

## Decision

- The bot's pieces live in the BRD modules: `strategies/`, `risk/`, `execution/`, `engine/`,
  `observability/` (see the README table).
- It stays **paper only**. `execution/alpaca_paper.py` can only construct a paper client.
- Alpaca is a broker, not a DEX. That makes it a stand-in, not the BRD's DeFi-first execution
  path (Epic 2) and not the stretch CEX integration (E2-US2). It is kept as a working
  end-to-end harness for strategy → risk → execution → journal while Epic 0 and Epic 2 are open.
- The run journal uses SQLite at `runtime/journal.db` (git-ignored) for now, not TimescaleDB.

## Update (2026-11-29)

The MA200 rules now also run on the common strategy interface as the TA rule
`ma_band` (`ta_ma200_band` in `config/default.toml`), backtested next to the other
strategies. A test checks that it agrees with the original `evaluate()`. The
standalone Alpaca bot is kept as-is for reference.

## Consequences

- When the common strategy interface (E3-US1, `receive(market_state) -> Optional[Orders]`)
  lands, `strategies/ma200_trend.py` should be ported onto it.
- `risk/pre_trade.py` covers part of E4-US4 (daily loss limit, cash, pending orders, pause
  file). Position-size cap, total exposure, max drawdown and the global kill switch (E4-US3)
  still need to be built.
- The duplicate-order guard (journal + Alpaca client order IDs) is a partial step towards E4-US6
  (startup reconciliation), not a full reconciliation.
- Journal storage should move to TimescaleDB once Epic 2 persistence exists.
