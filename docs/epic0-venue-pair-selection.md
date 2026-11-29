# Epic 0: Venue and pair selection report

**Status:** DRAFT for the Epic 0 gate. Needs review by the research lead (Bishal),
the PM and the sponsor. Nothing in this document is approved yet.
**Data as of:** 29 Nov 2026 (`docs/epic0/venue_scan.md`; re-run
`python -m tools.venue_scan` before the gate, since the BRD requires data no more
than 2 weeks old).
**Prepared by:** engineering, as input to E0-US1 to E0-US4.

## Recommendation

**Uniswap v3 on Base, starting with the WETH/USDC 0.05% pool.** It scores highest
(92/100), Arbitrum is a close second (90), and both run the same code. So the
choice is reversible by changing addresses in `config/default.toml`.

Read-only checks already pass against Base mainnet: the pool address matches
`factory.getPool(WETH, USDC, 500)`, the quoter returns sane quotes, and the live
paper loop ran end to end on real pool data.

## E0-US1: Scoring framework

Weights sum to 100. Each criterion is scored 1 (poor) to 5 (excellent).

| Criterion | Weight | Why this weight |
|---|---:|---|
| Liquidity and volume | 20 | Fills near the quoted price; enough history to backtest |
| Gas and swap fees | 20 | BRD: weighted heavily, because the live cap is tiny and costs dominate small trades |
| SDK and docs quality (Python) | 15 | Single engineer (BRD §12); Python stack |
| Testnet / fork support | 15 | Paper and integration tests need no capital (BRD §10) |
| RPC / indexer availability and cost | 10 | 24/7 data ingestion (E2-US1) |
| MEV exposure | 10 | Sandwiching is a named threat (BRD §10) |
| Pair suitability per strategy | 10 | A volatile major for TA/ML/range; a stable pair for live validation |

## E0-US2: Candidates scored

Measured inputs are from the 29 Nov 2026 scan. Scores marked † are engineering
judgment and should be checked by the research team.

| Venue | 24h DEX vol | Swap gas | Deepest WETH- or SOL/BNB-USD pool | Liq | Cost | SDK† | Fork† | RPC† | MEV† | Pairs | **Score** |
|---|---:|---:|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|---:|
| Uniswap v3 · Base | $99M | $0.0015 | WETH/USDC 0.3% $93M; 0.05% $6.9M | 4 | 5 | 5 | 5 | 5 | 4 | 4 | **92** |
| Uniswap v3 · Arbitrum | $41M | $0.0050 | WETH/USDC 0.05% $22M | 4 | 5 | 5 | 5 | 5 | 4 | 3 | **90** |
| Uniswap v3 · Ethereum | $356M | $0.024 | USDC/WETH 0.05% $67M | 5 | 3 | 5 | 5 | 5 | 2 | 5 | **86** |
| PancakeSwap v3 · BNB | $412M | $0.0041 | v3 pools not indexed by DefiLlama | 4 | 5 | 4 | 4 | 4 | 2 | 3 | **78** |
| Aerodrome · Base | $78M | $0.0015 | WETH/USDC CL100 $2.1M | 3 | 5 | 2 | 4 | 5 | 4 | 3 | **74** |
| Raydium · Solana | $84M | $0.0039 | SOL/USDC $12M | 4 | 5 | 2 | 2 | 3 | 3 | 4 | **68** |

Notes on the judgment scores:

- **SDK:** Uniswap v3 has the most Python examples and a stable, documented
  interface; PancakeSwap v3 copies that interface, so the same code works with new
  addresses. Aerodrome Slipstream uses its own interface with no Python SDK.
  Raydium needs a non-EVM stack (`solana-py` / `solders`) and would mean rewriting
  the data and execution layers.
- **Fork:** EVM chains fork locally with Anvil (`anvil --fork-url`). Solana has no
  equivalent that is as simple.
- **MEV:** Ethereum L1 and BNB Chain have public mempools with active sandwich
  bots. Base and Arbitrum order transactions through a sequencer with no public
  mempool, which removes most sandwiching. Backrunning still exists.
- **Gas:** gas is `eth_gasPrice × 150k gas`. For L2s this leaves out the L1 data
  fee, so real Base and Arbitrum costs are a few times higher. They are still
  cents.
- **Ethereum** gas is unusually low in this snapshot ($0.024). L1 gas has
  historically been 10–100× higher, hence the 3.

## E0-US3: Starting pairs

| Pair (Base, Uniswap v3) | Used by | Rationale | Depth / history checked |
|---|---|---|---|
| **WETH/USDC 0.05%** `0xd0b5…F224` | range, TA, ML strategies | Most liquid major. A 5 bp fee keeps round trips cheap at tiny size. | $6.9M TVL, ~$7M/day volume; Binance ETHUSDC daily history since 2022 (1,630 candles) |
| **USDC/USDT 0.01%** | first live validation trade | Lowest price risk: tests the whole path (approve, swap, reconcile) without market exposure | $0.25M TVL: fine for $5–10 trades (impact < 0.01%), too thin for anything larger |
| *(alternative)* WETH/USDC 0.3% | if 0.05% depth drops | 13× the depth, 6× the fee | $93M TVL |

The stable pair isn't in `config/default.toml` yet. Add it as a second `[[pairs]]`
entry once the gate approves it.

## E0-US4: Decision record and revisit triggers

Once approved, record the decision in Jira and in `AGENTS.md`, and update ADR 0004
from "dev default" to "decided".

Revisit the choice if any of these happens:

- the chosen pool's TVL falls below $2M for a week
- RPC error rate goes above 1% over a week, or the feed is stale more than once a day
- median swap cost goes above $0.10 for a week
- a sequencer outage lasts more than 1 hour, or there is a material security incident
  at the venue
