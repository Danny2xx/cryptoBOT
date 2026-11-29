"""Uniswap v3 pool state over RPC -> MarketState (E2-US1).

Reads ``slot0`` (current sqrt price) and the pool's quote-token balance (a depth
proxy for the paper simulator's price-impact model). On startup ``verify`` checks
the pool's token0/token1/fee on-chain against config, so a wrong pool address
fails loudly instead of feeding wrong prices.
"""

from datetime import datetime, timezone
from typing import Any

from data.market_state import MarketState

POOL_ABI: list[dict[str, Any]] = [
    {
        "name": "slot0",
        "type": "function",
        "stateMutability": "view",
        "inputs": [],
        "outputs": [
            {"name": "sqrtPriceX96", "type": "uint160"},
            {"name": "tick", "type": "int24"},
            {"name": "observationIndex", "type": "uint16"},
            {"name": "observationCardinality", "type": "uint16"},
            {"name": "observationCardinalityNext", "type": "uint16"},
            {"name": "feeProtocol", "type": "uint8"},
            {"name": "unlocked", "type": "bool"},
        ],
    },
    {
        "name": "token0",
        "type": "function",
        "stateMutability": "view",
        "inputs": [],
        "outputs": [{"name": "", "type": "address"}],
    },
    {
        "name": "token1",
        "type": "function",
        "stateMutability": "view",
        "inputs": [],
        "outputs": [{"name": "", "type": "address"}],
    },
    {
        "name": "fee",
        "type": "function",
        "stateMutability": "view",
        "inputs": [],
        "outputs": [{"name": "", "type": "uint24"}],
    },
]

ERC20_ABI: list[dict[str, Any]] = [
    {
        "name": "balanceOf",
        "type": "function",
        "stateMutability": "view",
        "inputs": [{"name": "owner", "type": "address"}],
        "outputs": [{"name": "", "type": "uint256"}],
    },
    {
        "name": "allowance",
        "type": "function",
        "stateMutability": "view",
        "inputs": [
            {"name": "owner", "type": "address"},
            {"name": "spender", "type": "address"},
        ],
        "outputs": [{"name": "", "type": "uint256"}],
    },
    {
        "name": "approve",
        "type": "function",
        "stateMutability": "nonpayable",
        "inputs": [
            {"name": "spender", "type": "address"},
            {"name": "amount", "type": "uint256"},
        ],
        "outputs": [{"name": "", "type": "bool"}],
    },
]


def price_from_sqrt(
    sqrt_price_x96: int, dec0: int, dec1: int, base_is_token0: bool
) -> float:
    """QUOTE per 1 BASE from a pool's sqrtPriceX96."""
    raw = (sqrt_price_x96 / 2**96) ** 2  # token1 raw units per token0 raw unit
    token1_per_token0 = raw * 10 ** (dec0 - dec1)
    if token1_per_token0 <= 0:
        raise ValueError("pool price is zero")
    return token1_per_token0 if base_is_token0 else 1 / token1_per_token0


class UniswapV3PoolFeed:
    def __init__(self, w3: Any, pair: dict[str, Any], venue: str):
        self.w3 = w3
        self.cfg = pair
        self.name = f"{venue}:{pair['name']}"
        self.venue = venue
        cs = w3.to_checksum_address
        self.pool_addr = cs(pair["pool"])
        self.base = cs(pair["base_token"])
        self.quote = cs(pair["quote_token"])
        self.pool = w3.eth.contract(address=self.pool_addr, abi=POOL_ABI)
        self.quote_token = w3.eth.contract(address=self.quote, abi=ERC20_ABI)
        self.base_is_token0 = self.base.lower() < self.quote.lower()

    def verify(self) -> None:
        t0 = self.pool.functions.token0().call()
        t1 = self.pool.functions.token1().call()
        fee = self.pool.functions.fee().call()
        expected = {self.base.lower(), self.quote.lower()}
        if {t0.lower(), t1.lower()} != expected:
            raise RuntimeError(
                f"{self.name}: pool {self.pool_addr} holds {t0}/{t1}, "
                f"config says {self.base}/{self.quote}"
            )
        if int(self.cfg.get("fee_tier", fee)) != fee:
            raise RuntimeError(f"{self.name}: pool fee {fee} != config fee_tier")
        self.base_is_token0 = t0.lower() == self.base.lower()

    def read(self) -> MarketState:
        sqrt_p = self.pool.functions.slot0().call()[0]
        bd, qd = int(self.cfg["base_decimals"]), int(self.cfg["quote_decimals"])
        dec0, dec1 = (bd, qd) if self.base_is_token0 else (qd, bd)
        price = price_from_sqrt(sqrt_p, dec0, dec1, self.base_is_token0)
        depth = self.quote_token.functions.balanceOf(self.pool_addr).call() / 10**qd
        return MarketState(
            venue=self.venue,
            pair=self.cfg["name"],
            timestamp=datetime.now(timezone.utc),
            price=price,
            liquidity=float(depth),
            source=f"rpc:{self.pool_addr}",
            extra={"block": int(self.w3.eth.block_number)},
        )
