# Backtest report

- Data: ETHUSDC_1d.csv (csv:ETHUSDC_1d.csv), 1630 bars, 2022-01-01 to 2026-11-28.
- Starting capital per strategy: 10,000 USDC.
- Fill model: next-bar open, 5 bps fee, 5 bps slippage, 0.02 gas per fill.
- The ML strategy trains walk-forward on past bars only; no future data.
- Risk limits are unconstrained in backtests (cash and no-shorting only).
- Replay speed: slowest strategy 1,364 events/sec (NFR: >1000).
- Past performance on this data does not predict live results.

## Results

| Strategy | Type | Total return | Annual return | Sharpe | Max drawdown | Win rate | Closed trades | Fills | Fees | Gas | End equity |
|---|---|---|---|---|---|---|---|---|---|---|---|
| range_grid | range | +4.8% | +1.1% | 0.15 | 22.9% | 89% | 36 | 77 | 44.09 | 1.54 | 10,482.18 |
| ta_ma_cross | ta | +2.5% | +0.6% | 0.13 | 26.8% | 31% | 16 | 32 | 75.46 | 0.64 | 10,250.22 |
| ta_ma200_band | ta | +19.0% | +4.0% | 0.28 | 29.2% | 29% | 7 | 14 | 40.70 | 0.28 | 11,900.14 |
| ml_logit | ml | -0.8% | -0.2% | 0.06 | 27.7% | 60% | 48 | 96 | 253.88 | 1.92 | 9,920.93 |
| baseline_buy_and_hold | buy_and_hold | -55.3% | -16.5% | 0.06 | 72.7% | 0% | 0 | 1 | 4.90 | 0.02 | 4,471.32 |
| baseline_noop | noop | +0.0% | +0.0% | 0.00 | 0.0% | 0% | 0 | 0 | 0.00 | 0.00 | 10,000.00 |

Trade logs: `trades_<strategy>.csv`. Equity curves: `equity.csv`, `report.html`.

### Parameter sensitivity: ta_ma_cross

| rules | total_return | sharpe | max_drawdown | closed_trades |
|---|---|---|---|---|
| type=ma_cross,fast=10,slow=30 | +47.4% | 0.49 | 26.8% | 28 |
| type=ma_cross,fast=20,slow=50 | +41.4% | 0.46 | 27.7% | 15 |
| type=ma_cross,fast=50,slow=200 | -18.9% | -0.09 | 43.5% | 4 |

### Parameter sensitivity: range_grid

| width_pct | levels | total_return | sharpe | max_drawdown | closed_trades |
|---|---|---|---|---|---|
| 0.1 | 3 | +4.0% | 0.15 | 27.2% | 26 |
| 0.1 | 5 | +5.6% | 0.16 | 27.4% | 62 |
| 0.1 | 8 | +2.9% | 0.13 | 27.9% | 126 |
| 0.2 | 3 | +9.9% | 0.20 | 24.7% | 14 |
| 0.2 | 5 | +4.8% | 0.15 | 22.9% | 36 |
| 0.2 | 8 | +3.9% | 0.13 | 23.1% | 87 |
| 0.3 | 3 | +10.1% | 0.21 | 23.7% | 8 |
| 0.3 | 5 | +7.4% | 0.18 | 21.1% | 23 |
| 0.3 | 8 | +1.8% | 0.11 | 22.3% | 52 |

### Parameter sensitivity: ml_logit

| enter_above | total_return | sharpe | max_drawdown | closed_trades |
|---|---|---|---|---|
| 0.52 | -23.5% | -0.18 | 40.9% | 76 |
| 0.55 | -0.8% | 0.06 | 27.7% | 48 |
| 0.6 | -11.6% | -0.36 | 17.0% | 10 |