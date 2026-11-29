# 0004 — Development default venue: Uniswap v3 on Base (pending the Epic 0 gate)

**Status:** Proposed. Becomes Decided when the Epic 0 gate approves it.
**Date:** 2026-11-29
**Owner:** Daniel Iyalekhue (engineering); decision owner: Bishal / PM / sponsor
**Related:** Epic 0, E2-US1, E4-US5, `docs/epic0-venue-pair-selection.md`

## Context

Epics 2–4 depend on a venue, and Epic 0 has not been approved. Engineering needs
something concrete to build and test against without pre-empting the selection.

## Decision

- Build against **Uniswap v3 on Base, WETH/USDC 0.05%**. It is the top-scoring
  candidate in the draft selection report (92/100).
- Keep every address in `config/default.toml`. The engine checks the pool's
  tokens and fee on-chain at startup, so a wrong address stops it before any price
  is used.
- Arbitrum (90/100) and PancakeSwap v3 on BNB Chain share the same contract
  interface. Switching to either means new addresses, not new code.

Addresses checked read-only against Base mainnet on 2026-11-29:

| Contract | Address | Check |
|---|---|---|
| WETH/USDC 0.05% pool | `0xd0b53D9277642d899DF5C87A3966A349A798F224` | equals `UniswapV3Factory.getPool(WETH, USDC, 500)` |
| QuoterV2 | `0x3d4e44Eb1374240CE5F1B871ab261CD16335B76a` | returned a 10 USDC → WETH quote matching the pool price |
| SwapRouter02 | `0x2626664c2603336E57B271c5C0b26F421741e481` | contract code present; `exactInputSingle` selector `0x04e45aaf` |

## Consequences

- If the gate picks a non-EVM venue (Raydium), the data and execution layers need a
  Solana implementation. The engine, risk, strategies and backtester are unaffected.
- When the gate approves, record the decision in Jira and in `AGENTS.md`, and set
  this ADR to Decided.
