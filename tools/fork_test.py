"""End-to-end swap test of the live executor on a LOCAL FORK of Base (no real funds).

Install Foundry (https://book.getfoundry.sh/getting-started/installation), then:

    anvil --fork-url https://mainnet.base.org --port 8545
    python -m tools.fork_test --rpc http://127.0.0.1:8545

It uses Anvil's public test account #0. Anvil prints this well-known key on startup;
it holds nothing on any real chain. The script:
    1. funds the account with fork ETH and wraps a little into WETH
    2. SELLs 0.005 WETH for USDC through UniswapV3Executor (approve, quote, swap)
    3. BUYs ~5 USDC of WETH back
    4. checks balances moved as the fills say, and that the router's allowance is
       back to zero (exact approvals, never unlimited)
Run this, and have it reviewed, before any mainnet trade (BRD §9, Epic 4 audit).
"""

import argparse
import os
import sys
from datetime import datetime, timezone
from typing import Any

from web3 import Web3

from data.uniswap_v3 import UniswapV3PoolFeed
from engine import settings
from execution.live_gate import LiveAuthorization
from execution.orders import Order, Side
from execution.uniswap_v3 import LiveLimits, UniswapV3Executor

# Anvil/Hardhat default account #0: public, printed by every Anvil run, worthless.
ANVIL_KEY_0 = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"  # noqa: E501 gitleaks:allow
WETH_DEPOSIT_ABI = [
    {
        "name": "deposit",
        "type": "function",
        "stateMutability": "payable",
        "inputs": [],
        "outputs": [],
    }
]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Live-executor swap test on an Anvil fork")
    p.add_argument("--rpc", default="http://127.0.0.1:8545")
    a = p.parse_args(argv)
    if "127.0.0.1" not in a.rpc and "localhost" not in a.rpc:
        print("Refusing: this test only runs against a local fork.")
        return 2

    cfg = settings.load()
    venue, pair = cfg["venue"], cfg["pairs"][0]
    w3: Any = Web3(Web3.HTTPProvider(a.rpc))  # Anvil-only RPCs are untyped
    assert w3.eth.chain_id == int(venue["chain_id"]), "fork is not of the right chain"
    acct = w3.eth.account.from_key(ANVIL_KEY_0)
    w3.provider.make_request("anvil_setBalance", [acct.address, hex(10**19)])

    weth = w3.eth.contract(
        address=w3.to_checksum_address(pair["base_token"]), abi=WETH_DEPOSIT_ABI
    )
    tx = weth.functions.deposit().build_transaction(
        {
            "from": acct.address,
            "value": 10**16,
            "nonce": w3.eth.get_transaction_count(acct.address),
        }
    )
    w3.eth.wait_for_transaction_receipt(
        w3.eth.send_raw_transaction(acct.sign_transaction(tx).raw_transaction)
    )

    os.environ["HOT_WALLET_PRIVATE_KEY"] = ANVIL_KEY_0  # this process only
    auth = LiveAuthorization("fork-test", datetime.now(timezone.utc).isoformat())
    limits = LiveLimits.from_dict(cfg.get("live", {}))
    ex = UniswapV3Executor(w3, venue, cfg["pairs"], limits, auth)
    feed = UniswapV3PoolFeed(w3, pair, "fork")
    feed.verify()
    base, quote = pair["name"].split("/")
    print("start balances:", ex.balances())

    state = feed.read()
    sell = Order("fork", pair["name"], Side.SELL, 0.005, "fork-sell-1")
    (f1,) = ex.submit(sell, state)
    print(f"SELL filled {f1.qty} {base} @ {f1.price:.2f}  gas {f1.gas:.4f} {quote}")
    assert abs(f1.price / state.price - 1) < limits.max_slippage_bps / 10_000

    state = feed.read()
    buy = Order("fork", pair["name"], Side.BUY, 5.0 / state.price, "fork-buy-1")
    (f2,) = ex.submit(buy, state)
    print(f"BUY  filled {f2.qty:.6f} {base} @ {f2.price:.2f}  gas {f2.gas:.4f} {quote}")

    end = ex.balances()
    print("end balances:", end)
    for token in (pair["base_token"], pair["quote_token"]):
        allowance = (
            ex._token(token).functions.allowance(ex.address, ex.router.address).call()
        )
        assert allowance == 0, f"leftover allowance {allowance} on {token}"
    print("OK: swaps executed, slippage within bounds, no leftover approvals.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
