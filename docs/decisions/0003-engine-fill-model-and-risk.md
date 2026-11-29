# 0003 — One engine for backtest, paper and live; next-bar fills; risk before venue

**Status:** Decided
**Date:** 2026-11-29
**Owner:** Daniel Iyalekhue
**Related:** E3-US1, E3-US5, E2-US3, E4-US2..US4, E4-US6, BRD §4, §7, §12

## Context

The BRD wants the same strategy code in backtest and live (E3-US5), realistic paper
fills (E2-US3), and every order to clear risk checks before any venue (E4-US4). With
a single engineer, there should be as few code paths as possible.

## Decision

- **One `Engine` class** (`engine/core.py`) drives every mode. Only the event source
  changes (CSV replay or live pool reads) and the executor (`PaperSimulator` or
  `UniswapV3Executor`).
- **Strategy interface:** `receive(MarketState) -> list[Order] | None`, plus
  optional `on_fill`, `on_reject`, `cancel` and state hooks. Each strategy has its
  own book (capital allocation), which gives per-strategy and aggregate P&L
  (E5-US1).
- **Fills never use the bar that produced the signal.** Market orders fill at the
  next event's open, which avoids look-ahead bias (BRD §12). Limit orders fill when
  the bar's low or high crosses the limit.
- **Risk counts resting orders as if filled.** A grid of limit orders cannot get
  past position, exposure or capital limits one order at a time.
- **Kill switch is a file**, so any process (CLI, risk manager, SSH) can trip it.
  A watcher thread polls every 0.25s, which meets the <1s NFR.
- **Strategies run on candles in live mode too.** The runner aggregates pool reads
  into candles of `runner.bar_seconds`, so live decisions use the same bar type the
  strategies were backtested on.
- **State is saved as a JSON snapshot after each candle and reconciled on start.**
  It is atomic (written then renamed) and simple to inspect. TimescaleDB stores
  ticks, candles and events for analysis, but trading never depends on it being up.

## Consequences

- Replay speed is about 1,100–1,400 events/sec on a laptop with all strategies
  (NFR >1000). It is dominated by ML walk-forward retraining. Vectorized features
  keep it above target.
- AMM "limit orders" are conditional swaps held in memory. They are lost on restart
  by design, and strategies re-place them from their saved state.
- Splitting ingestion and strategy into separate services over Redis is possible
  later (events are already published on `ctb.<kind>`), but is not needed at this
  scale.
