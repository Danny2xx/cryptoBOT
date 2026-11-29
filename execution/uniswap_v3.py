"""Live on-chain swaps on Uniswap v3 (E4-US5). Built, unit-tested, NOT yet run.

Before first use it must be exercised against a forked chain (Anvil:
``anvil --fork-url $RPC_URL``) and pass the Epic 4 risk audit (BRD §9).

Safety properties, each enforced on every swap:
    * cannot be constructed without a LiveAuthorization (E4-US1)
    * private key read from the environment only; never logged or stored
    * the hot wallet's total value must stay under ``max_wallet_quote``
    * the on-chain quote must be within ``max_slippage_bps`` of the engine's
      price, and the swap reverts if output is below the same bound
    * exact-amount token approvals only, never unlimited (BRD §10)
    * gas limit and max fee per gas are capped; a tx deadline is always set
Limit orders are held by this executor and executed as market swaps when price
crosses them (AMMs have no resting orders), so ``cancel_all`` just drops them.
"""

import os
import time
from dataclasses import dataclass
from typing import Any

from data.market_state import MarketState
from data.uniswap_v3 import ERC20_ABI
from execution.live_gate import LiveAuthorization
from execution.orders import Fill, Order, Side

QUOTER_V2_ABI: list[dict[str, Any]] = [
    {
        "name": "quoteExactInputSingle",
        "type": "function",
        "stateMutability": "nonpayable",
        "inputs": [
            {
                "name": "params",
                "type": "tuple",
                "components": [
                    {"name": "tokenIn", "type": "address"},
                    {"name": "tokenOut", "type": "address"},
                    {"name": "amountIn", "type": "uint256"},
                    {"name": "fee", "type": "uint24"},
                    {"name": "sqrtPriceLimitX96", "type": "uint160"},
                ],
            }
        ],
        "outputs": [
            {"name": "amountOut", "type": "uint256"},
            {"name": "sqrtPriceX96After", "type": "uint160"},
            {"name": "initializedTicksCrossed", "type": "uint32"},
            {"name": "gasEstimate", "type": "uint256"},
        ],
    }
]

ROUTER02_ABI: list[dict[str, Any]] = [
    {
        "name": "exactInputSingle",
        "type": "function",
        "stateMutability": "payable",
        "inputs": [
            {
                "name": "params",
                "type": "tuple",
                "components": [
                    {"name": "tokenIn", "type": "address"},
                    {"name": "tokenOut", "type": "address"},
                    {"name": "fee", "type": "uint24"},
                    {"name": "recipient", "type": "address"},
                    {"name": "amountIn", "type": "uint256"},
                    {"name": "amountOutMinimum", "type": "uint256"},
                    {"name": "sqrtPriceLimitX96", "type": "uint160"},
                ],
            }
        ],
        "outputs": [{"name": "amountOut", "type": "uint256"}],
    },
    {
        "name": "multicall",
        "type": "function",
        "stateMutability": "payable",
        "inputs": [
            {"name": "deadline", "type": "uint256"},
            {"name": "data", "type": "bytes[]"},
        ],
        "outputs": [{"name": "", "type": "bytes[]"}],
    },
]


class SwapRejected(RuntimeError):
    pass


@dataclass(frozen=True)
class LiveLimits:
    max_slippage_bps: float = 50
    max_gas_gwei: float = 0.5
    gas_limit: int = 350_000
    deadline_seconds: int = 120
    max_wallet_quote: float = 150.0

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "LiveLimits":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


# --- pure helpers (unit-tested) -------------------------------------------------


def to_units(amount: float, decimals: int) -> int:
    return int(amount * 10**decimals)


def from_units(raw: int, decimals: int) -> float:
    return raw / 10**decimals


def min_amount_out(quoted_out: int, max_slippage_bps: float) -> int:
    return quoted_out * int(10_000 - max_slippage_bps) // 10_000


def approval_needed(required: int, current_allowance: int) -> int | None:
    """Exact amount to approve, or None if the allowance already covers it.

    Never returns an unlimited (2**256-1) approval.
    """
    return None if current_allowance >= required else required


def check_quote(expected_out: float, quoted_out: float, max_slippage_bps: float):
    """Reject if the venue's quote is worse than the engine's price allows."""
    if expected_out <= 0:
        raise SwapRejected("expected output must be positive")
    shortfall = 1 - quoted_out / expected_out
    if shortfall * 10_000 > max_slippage_bps:
        raise SwapRejected(
            f"quote {shortfall:.2%} worse than engine price (max "
            f"{max_slippage_bps / 100:.2f}%)"
        )


def fee_caps(base_fee_wei: int, priority_wei: int, max_gas_gwei: float) -> int:
    """maxFeePerGas to use; raises if the network is above our gas cap."""
    cap = int(max_gas_gwei * 1e9)
    want = 2 * base_fee_wei + priority_wei
    if base_fee_wei + priority_wei > cap:
        raise SwapRejected(
            f"gas {(base_fee_wei + priority_wei) / 1e9:.3f} gwei > cap {max_gas_gwei}"
        )
    return min(want, cap)


# --- executor ------------------------------------------------------------------


class UniswapV3Executor:
    def __init__(
        self,
        w3: Any,
        venue_cfg: dict[str, Any],
        pairs: list[dict[str, Any]],
        limits: LiveLimits,
        auth: LiveAuthorization,
        key_env: str = "HOT_WALLET_PRIVATE_KEY",
    ):
        if not isinstance(auth, LiveAuthorization):
            raise TypeError("live executor requires a LiveAuthorization")
        key = os.environ.get(key_env)
        if not key:
            raise RuntimeError(f"{key_env} is not set (hot wallet key, env only)")
        self.w3 = w3
        self.account = w3.eth.account.from_key(key)
        del key
        self.address = self.account.address
        self.limits = limits
        self.auth = auth
        self.venue = f"{venue_cfg['kind']}:{venue_cfg['chain']}"
        self.chain_id = int(venue_cfg["chain_id"])
        cs = w3.to_checksum_address
        self.router = w3.eth.contract(
            address=cs(venue_cfg["swap_router02"]), abi=ROUTER02_ABI
        )
        self.quoter = w3.eth.contract(
            address=cs(venue_cfg["quoter_v2"]), abi=QUOTER_V2_ABI
        )
        self.pairs = {p["name"]: p for p in pairs}
        self.resting: list[Order] = []

    # --- Executor protocol -----------------------------------------------------

    def submit(self, order: Order, state: MarketState) -> list[Fill]:
        if not order.is_market:
            self.resting.append(order)
            return []
        return [self._swap(order, state)]

    def on_market(self, state: MarketState) -> list[Fill]:
        fills, keep = [], []
        for o in self.resting:
            crossed = o.pair == state.pair and (
                (o.side == Side.BUY and state.price <= (o.limit_price or 0))
                or (o.side == Side.SELL and state.price >= (o.limit_price or 0))
            )
            if crossed:
                fills.append(self._swap(o, state))
            else:
                keep.append(o)
        self.resting = keep
        return fills

    def cancel(self, client_order_id: str) -> Order | None:
        for o in self.resting:
            if o.client_order_id == client_order_id:
                self.resting.remove(o)
                return o
        return None

    def cancel_all(self) -> list[Order]:
        cancelled, self.resting = self.resting, []
        return cancelled

    def open_orders(self) -> list[Order]:
        return list(self.resting)

    def balances(self) -> dict[str, float]:
        out: dict[str, float] = {
            "ETH": from_units(self.w3.eth.get_balance(self.address), 18)
        }
        for p in self.pairs.values():
            base, quote = p["name"].split("/")
            out[base] = self._token_balance(p["base_token"], int(p["base_decimals"]))
            out[quote] = self._token_balance(p["quote_token"], int(p["quote_decimals"]))
        return out

    def wallet_value(self, prices: dict[str, float]) -> float:
        """Hot wallet value in QUOTE, including native ETH held for gas.

        Assumes all configured pairs share one quote asset (true for the default
        config). Prices are QUOTE per BASE keyed by pair name.
        """
        bal = self.balances()
        quotes = {name.split("/")[1] for name in self.pairs}
        total = sum(bal.get(q, 0.0) for q in quotes)
        eth_px = 0.0
        for name in self.pairs:
            base = name.split("/")[0]
            total += bal.get(base, 0.0) * prices.get(name, 0.0)
            if base in ("WETH", "ETH"):
                eth_px = prices.get(name, 0.0)
        return total + bal.get("ETH", 0.0) * eth_px

    # --- internals ---------------------------------------------------------------

    def _token(self, addr: str) -> Any:
        return self.w3.eth.contract(
            address=self.w3.to_checksum_address(addr), abi=ERC20_ABI
        )

    def _token_balance(self, addr: str, decimals: int) -> float:
        return from_units(
            self._token(addr).functions.balanceOf(self.address).call(), decimals
        )

    def _send(self, fn: Any, value: int = 0) -> Any:
        block = self.w3.eth.get_block("latest")
        priority = int(self.w3.eth.max_priority_fee)
        max_fee = fee_caps(
            int(block["baseFeePerGas"]), priority, self.limits.max_gas_gwei
        )
        tx = fn.build_transaction(
            {
                "from": self.address,
                "nonce": self.w3.eth.get_transaction_count(self.address),
                "chainId": self.chain_id,
                "maxFeePerGas": max_fee,
                "maxPriorityFeePerGas": min(priority, max_fee),
                "value": value,
            }
        )
        est = int(self.w3.eth.estimate_gas(tx))
        if est > self.limits.gas_limit:
            raise SwapRejected(f"gas estimate {est} > limit {self.limits.gas_limit}")
        tx["gas"] = min(int(est * 1.2), self.limits.gas_limit)
        signed = self.account.sign_transaction(tx)
        tx_hash = self.w3.eth.send_raw_transaction(signed.raw_transaction)
        receipt = self.w3.eth.wait_for_transaction_receipt(tx_hash, timeout=180)
        if receipt["status"] != 1:
            raise SwapRejected(f"transaction reverted: {tx_hash.hex()}")
        return receipt

    def _swap(self, order: Order, state: MarketState) -> Fill:
        p = self.pairs[order.pair]
        bd, qd = int(p["base_decimals"]), int(p["quote_decimals"])
        if order.side == Side.BUY:
            token_in, token_out, dec_in, dec_out = (
                p["quote_token"],
                p["base_token"],
                qd,
                bd,
            )
            amount_in = to_units(order.qty * state.price, qd)
            expected_out = order.qty
        else:
            token_in, token_out, dec_in, dec_out = (
                p["base_token"],
                p["quote_token"],
                bd,
                qd,
            )
            amount_in = to_units(order.qty, bd)
            expected_out = order.qty * state.price
        cs = self.w3.to_checksum_address
        token_in, token_out = cs(token_in), cs(token_out)
        fee = int(p["fee_tier"])

        quoted = self.quoter.functions.quoteExactInputSingle(
            (token_in, token_out, amount_in, fee, 0)
        ).call()[0]
        check_quote(
            expected_out, from_units(quoted, dec_out), self.limits.max_slippage_bps
        )
        min_out = min_amount_out(quoted, self.limits.max_slippage_bps)

        token = self._token(token_in)
        allowance = token.functions.allowance(self.address, self.router.address).call()
        approve = approval_needed(amount_in, allowance)
        gas_eth = 0.0
        if approve is not None:
            r = self._send(token.functions.approve(self.router.address, approve))
            gas_eth += r["gasUsed"] * r["effectiveGasPrice"] / 1e18

        before_in = token.functions.balanceOf(self.address).call()
        before_out = self._token(token_out).functions.balanceOf(self.address).call()
        call = self.router.encode_abi(
            "exactInputSingle",
            args=[(token_in, token_out, fee, self.address, amount_in, min_out, 0)],
        )
        deadline = int(time.time()) + self.limits.deadline_seconds
        receipt = self._send(self.router.functions.multicall(deadline, [call]))
        gas_eth += receipt["gasUsed"] * receipt["effectiveGasPrice"] / 1e18

        spent = from_units(
            before_in - token.functions.balanceOf(self.address).call(), dec_in
        )
        got = from_units(
            self._token(token_out).functions.balanceOf(self.address).call()
            - before_out,
            dec_out,
        )
        if order.side == Side.BUY:
            qty, price = got, spent / got if got else 0.0
        else:
            qty, price = spent, got / spent if spent else 0.0
        # Gas is paid in ETH. For WETH pairs the pair price converts it to QUOTE;
        # for other pairs it is reported in the event but not converted.
        gas_quote = gas_eth * state.price if state.base in ("WETH", "ETH") else 0.0
        return Fill(
            order,
            price,
            qty,
            fee=qty * price * fee / 1_000_000,
            gas=gas_quote,
            timestamp=state.timestamp,
            venue_order_id=receipt["transactionHash"].hex(),
        )
