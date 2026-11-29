# Engineering input to the final findings document (E5-US4)

**Status:** draft input from engineering for the final write-up (Khurram / Affan).
Figures are from `docs/reports/2026-11-29-backtest/`.

## 1. Strategy comparison (backtest, ETH/USDC daily, Jan 2022 to Nov 2026)

Each strategy started with 10,000 USDC. Costs were 5 bp fee, 5 bp slippage and gas
per fill, with fills at the next bar's open.

| Strategy | Return | Max drawdown | Sharpe | Closed trades |
|---|---:|---:|---:|---:|
| Range grid (rule-based) | +4.8% | 22.9% | 0.15 | 36 |
| MA cross + RSI (TA) | +2.5% | 26.8% | 0.13 | 16 |
| 200D MA band (TA, original paper bot) | +19.0% | 29.2% | 0.28 | 7 |
| Logistic model (ML, walk-forward) | −0.8% | 27.7% | 0.06 | 48 |
| Buy and hold (baseline) | −55.3% | 72.7% | 0.06 | — |
| No-op (baseline) | 0.0% | 0.0% | — | — |

What the numbers support:

- **Every active strategy lost far less than buy-and-hold** in a period when ETH
  fell about 55%. Mostly that is because they were out of the market much of the
  time. None of them made meaningful money.
- **The ML model has no detectable edge.** On held-out data its accuracy is 51.7%,
  against 50.4% for always guessing the majority class. Results swing a lot with
  the entry threshold (sensitivity table: −23% to −1%). This is the BRD §12
  overfitting risk showing up as expected. The point of Epic 6 was the rails: model
  orders go through the same risk manager (tested), and serving runs as a separate
  process.
- **Parameters matter more than strategy type.** The MA cross ranges from −19% to
  +47% depending on the windows. Choosing parameters on this same history would be
  overfitting: hold out recent data before trusting any setting.

## 2. Venue and pair findings

See `docs/epic0-venue-pair-selection.md`. Uniswap v3 on Base scores highest. Swap
gas is fractions of a cent, so for tiny trades the 5 bp pool fee dominates cost.
CEX comparison (stretch E2-US2) was not reached.

## 3. Platform limitations

- Backtests use Binance ETHUSDC candles as a stand-in for the Base pool price.
  Pool-level history needs an indexer (Uniswap subgraph or Dune), which was not
  built. Expect small basis differences.
- The paper fill model approximates AMM price impact as notional / pool quote
  balance. That is conservative for concentrated liquidity near the current tick,
  but it is not an exact tick-by-tick simulation.
- Limit orders on an AMM are conditional swaps held by the engine, not resting
  venue orders. If the engine is down, they don't exist.
- The live executor is unit-tested and its quote and encoding calls were checked
  read-only against Base mainnet. **It has not sent a swap yet.** `tools/fork_test.py`
  (Anvil fork) must pass first.
- There is one engine process. Redis carries events out (dashboard and other
  consumers) but is not yet used to split ingestion and strategy into separate
  services.
- Single engineer: the bus-factor risk remains (BRD §12).

## 4. Risk-control validation

All of these are automated tests that run in CI:

- the kill switch halts within 1 second and cancels open orders
- a drawdown breach trips the kill switch automatically
- live mode needs `LIVE_ENABLED`, an operator ID and a typed phrase, and the
  authorization is logged
- capital cap, position size, total exposure, daily loss and no-shorting are each
  enforced, with resting orders counted
- approvals are exact amounts only
- quotes worse than the slippage bound, and gas above the cap, are refused
- startup reconciliation blocks trading when the books and the wallet disagree

Still outstanding (people, not code):

- the witnessed kill-switch drill (`docs/kill-switch-test.md`)
- sponsor approval of the capital cap
- Bishal's risk parameters, which replace the placeholders in `config/default.toml`

## 5. Recommendations

1. Approve Epic 0 (or amend it). Then run `tools/fork_test.py` and the witnessed
   drill, set the real risk parameters and cap, and make one $5–10 validation trade
   on USDC/USDT.
2. Treat strategy results as a test of the plumbing, not as alpha. Before any
   further investment, get out-of-sample validation on recent data and pool-level
   history.
3. If the project continues, split ingestion and strategy into separate services
   over Redis, and add pool-history indexing.
