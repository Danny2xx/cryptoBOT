"""Epic 0 data pull (E0-US2): current volume, pool depth and swap cost per candidate.

    python -m tools.venue_scan              # writes docs/epic0/venue_scan.json + .md

Sources (public, no API keys): DefiLlama DEX volumes and pool TVL/volume, DefiLlama
coin prices, and each chain's public RPC for the current gas price. Re-run before
the Epic 0 gate: the BRD requires data no more than 2 weeks old.
"""

import json
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

UA = {"User-Agent": "ctb-venue-scan", "Content-Type": "application/json"}
OUT = Path(__file__).resolve().parent.parent / "docs" / "epic0"

# (label, defillama chain slug, defillama dex slugs, yields project slugs)
CANDIDATES = [
    (
        "Uniswap v3/v4 · Ethereum",
        "ethereum",
        ["uniswap-v3", "uniswap-v4"],
        ["uniswap-v3", "uniswap-v4"],
    ),
    (
        "Uniswap v3/v4 · Arbitrum",
        "arbitrum",
        ["uniswap-v3", "uniswap-v4"],
        ["uniswap-v3", "uniswap-v4"],
    ),
    (
        "Uniswap v3/v4 · Base",
        "base",
        ["uniswap-v3", "uniswap-v4"],
        ["uniswap-v3", "uniswap-v4"],
    ),
    (
        "Aerodrome · Base",
        "base",
        ["aerodrome-slipstream", "aerodrome-v1"],
        ["aerodrome-slipstream", "aerodrome-v1"],
    ),
    (
        "PancakeSwap v3 · BNB Chain",
        "bsc",
        ["pancakeswap-amm-v3", "pancakeswap-infinity"],
        # DefiLlama yields does not index PancakeSwap v3 pools; v2 is shown instead.
        ["pancakeswap-amm-v3", "pancakeswap-infinity", "pancakeswap-amm"],
    ),
    ("Raydium · Solana", "solana", ["raydium-amm"], ["raydium-amm"]),
]

# Pairs relevant to the strategies: a liquid major and a stable pair per chain.
PAIR_SYMBOLS = {
    "ethereum": ["WETH-USDC", "USDC-WETH", "USDC-USDT"],
    "arbitrum": ["WETH-USDC", "USDC-WETH", "USDC-USDT"],
    "base": ["WETH-USDC", "USDC-WETH", "USDC-USDT", "USDC-USDBC"],
    "bsc": ["WBNB-USDT", "USDT-WBNB", "WBNB-BUSD", "USDT-USDC", "USDC-USDT"],
    "solana": ["SOL-USDC", "WSOL-USDC", "USDC-USDT"],
}
YIELD_CHAIN = {
    "ethereum": "Ethereum",
    "arbitrum": "Arbitrum",
    "base": "Base",
    "bsc": "BSC",
    "solana": "Solana",
}

RPC = {
    "ethereum": "https://ethereum-rpc.publicnode.com",
    "arbitrum": "https://arb1.arbitrum.io/rpc",
    "base": "https://mainnet.base.org",
    "bsc": "https://bsc-dataseed.bnbchain.org",
}
NATIVE = {
    "ethereum": "ethereum",
    "arbitrum": "ethereum",
    "base": "ethereum",
    "bsc": "binancecoin",
    "solana": "solana",
}
SWAP_GAS = 150_000  # typical single-hop v3 swap; L2s add an L1 data fee on top
SOLANA_SWAP_LAMPORTS = 5_000 + 50_000  # base fee + a modest priority fee


def get(url: str, body: dict[str, Any] | None = None, timeout: int = 60) -> Any:
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request(url, data, UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:  # nosec B310
        return json.loads(r.read())


def chain_volumes(chain: str) -> dict[str, dict[str, float]]:
    d = get(
        f"https://api.llama.fi/overview/dexs/{chain}"
        "?excludeTotalDataChart=true&excludeTotalDataChartBreakdown=true"
    )
    return {
        p["slug"]: {"v24h": p.get("total24h") or 0.0, "v30d": p.get("total30d") or 0.0}
        for p in d.get("protocols", [])
        if p.get("slug")
    }


def gas_cost_usd(chain: str, prices: dict[str, float]) -> float | None:
    px = prices.get(NATIVE[chain])
    if px is None:
        return None
    if chain == "solana":
        return SOLANA_SWAP_LAMPORTS / 1e9 * px
    try:
        res = get(RPC[chain], {"jsonrpc": "2.0", "id": 1, "method": "eth_gasPrice"}, 20)
        return int(res["result"], 16) * SWAP_GAS / 1e18 * px
    except Exception:
        return None


def scan() -> dict[str, Any]:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    coins = ",".join(f"coingecko:{c}" for c in set(NATIVE.values()))
    prices = {
        k.split(":")[1]: v["price"]
        for k, v in get(f"https://coins.llama.fi/prices/current/{coins}")[
            "coins"
        ].items()
    }
    pools = get("https://yields.llama.fi/pools")["data"]
    vols = {c: chain_volumes(c) for c in {c[1] for c in CANDIDATES}}
    gas = {c: gas_cost_usd(c, prices) for c in {c[1] for c in CANDIDATES}}

    rows = []
    for label, chain, dex_slugs, projects in CANDIDATES:
        v = vols[chain]
        v24 = sum(v.get(s, {}).get("v24h", 0.0) for s in dex_slugs)
        v30 = sum(v.get(s, {}).get("v30d", 0.0) for s in dex_slugs)
        best: dict[str, dict[str, Any]] = {}
        for p in pools:
            if p.get("chain") != YIELD_CHAIN[chain] or p.get("project") not in projects:
                continue
            sym = (p.get("symbol") or "").upper()
            if sym not in PAIR_SYMBOLS[chain]:
                continue
            key = "-".join(sorted(sym.split("-")))
            if p.get("tvlUsd", 0) > best.get(key, {}).get("tvl_usd", 0):
                best[key] = {
                    "symbol": sym,
                    "project": p["project"],
                    "fee_tier": p.get("poolMeta"),
                    "tvl_usd": p.get("tvlUsd", 0.0),
                    "volume_1d_usd": p.get("volumeUsd1d"),
                    "pool_id": p.get("pool"),
                }
        rows.append(
            {
                "venue": label,
                "chain": chain,
                "dex_volume_24h_usd": v24,
                "dex_volume_30d_usd": v30,
                "swap_gas_usd": gas[chain],
                "pairs": sorted(best.values(), key=lambda x: -x["tvl_usd"]),
            }
        )
    return {"generated_at": now, "native_prices_usd": prices, "candidates": rows}


def to_markdown(d: dict[str, Any]) -> str:
    lines = [
        f"# Venue scan, {d['generated_at']}",
        "",
        "Generated by `python -m tools.venue_scan`. Volumes: DefiLlama DEX overview "
        "(sum of the listed protocol versions on that chain). Pools: DefiLlama yields "
        "(largest pool per pair). Gas: current `eth_gasPrice` x 150k gas x native "
        "price; L2 figures exclude the L1 data fee, so real L2 costs are somewhat "
        "higher.",
        "",
        "| Venue | DEX vol 24h | DEX vol 30d | Swap gas (USD) | Deepest pools (TVL) |",
        "|---|---:|---:|---:|---|",
    ]
    for r in d["candidates"]:
        gas = f"{r['swap_gas_usd']:.4f}" if r["swap_gas_usd"] is not None else "n/a"
        pools = (
            "; ".join(
                f"{p['symbol']} {p['fee_tier'] or ''} ${p['tvl_usd'] / 1e6:,.1f}M"
                for p in r["pairs"][:3]
            )
            or "none found"
        )
        lines.append(
            f"| {r['venue']} | ${r['dex_volume_24h_usd'] / 1e6:,.0f}M | "
            f"${r['dex_volume_30d_usd'] / 1e9:,.1f}B | {gas} | {pools} |"
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    d = scan()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "venue_scan.json").write_text(json.dumps(d, indent=2))
    (OUT / "venue_scan.md").write_text(to_markdown(d), encoding="utf-8")
    print(to_markdown(d))
    return 0


if __name__ == "__main__":
    sys.exit(main())
