"""TA-signal strategy (E3-US3): composable indicator rules, tuned from config.

Each rule votes +1 (bullish), -1 (bearish), 0 (neutral) or None (warming up).
``entry_mode`` / ``exit_mode`` decide whether ``all`` rules must agree or ``any``
single rule is enough. Long-only: it never shorts.

params:
    rules: list of rule dicts, any mix of
        {"type": "ma_cross", "fast": 20, "slow": 50}
        {"type": "rsi", "length": 14, "buy_below": 30, "sell_above": 70}
        {"type": "bollinger", "length": 20, "k": 2.0}   # mean reversion
        {"type": "ma_band", "length": 200, "entry_pct": 0.01, "exit_pct": 0.03}
    entry_mode: "all" | "any" (default "all")
    exit_mode:  "all" | "any" (default "any")
    position_pct: fraction of equity per entry (default 0.95)

The ``ma_band`` rule is the BTC 200-day MA trend filter (strategies/pine/), so the
original paper bot's rules run on this interface too.
"""

from typing import Any

from data.market_state import MarketState
from execution.orders import Order
from strategies.base import Strategy
from strategies.indicators import RSI, SMA, Bollinger


class Rule:
    def vote(self, price: float) -> int | None:
        raise NotImplementedError


class MACross(Rule):
    def __init__(self, fast: int = 20, slow: int = 50):
        if fast >= slow:
            raise ValueError("ma_cross needs fast < slow")
        self.fast, self.slow = SMA(fast), SMA(slow)

    def vote(self, price):
        f, s = self.fast.update(price), self.slow.update(price)
        if f is None or s is None:
            return None
        return 1 if f > s else -1 if f < s else 0


class RSIRule(Rule):
    def __init__(self, length: int = 14, buy_below: float = 30, sell_above: float = 70):
        self.rsi = RSI(length)
        self.buy_below, self.sell_above = buy_below, sell_above

    def vote(self, price):
        r = self.rsi.update(price)
        if r is None:
            return None
        return 1 if r <= self.buy_below else -1 if r >= self.sell_above else 0


class BollingerRule(Rule):
    def __init__(self, length: int = 20, k: float = 2.0):
        self.bb = Bollinger(length, k)

    def vote(self, price):
        bands = self.bb.update(price)
        if bands is None:
            return None
        _, upper, lower = bands
        return 1 if price <= lower else -1 if price >= upper else 0


class MABand(Rule):
    def __init__(self, length: int = 200, entry_pct: float = 0.01, exit_pct=0.03):
        self.ma = SMA(length)
        self.entry_pct, self.exit_pct = entry_pct, exit_pct

    def vote(self, price):
        m = self.ma.update(price)
        if m is None:
            return None
        if price >= m * (1 + self.entry_pct):
            return 1
        if price <= m * (1 - self.exit_pct):
            return -1
        return 0


RULES = {"ma_cross": MACross, "rsi": RSIRule, "bollinger": BollingerRule}
RULES["ma_band"] = MABand


def build_rule(spec: dict[str, Any]) -> Rule:
    spec = dict(spec)
    kind = spec.pop("type")
    if kind not in RULES:
        raise ValueError(f"unknown TA rule {kind!r}; choose from {sorted(RULES)}")
    return RULES[kind](**spec)


def _combine(votes: list[int], want: int, mode: str) -> bool:
    hits = [v == want for v in votes]
    return all(hits) if mode == "all" else any(hits)


class TASignalStrategy(Strategy):
    needs_warmup = True

    def __init__(self, name, pair, params=None):
        super().__init__(name, pair, params)
        specs = self.params.get("rules") or [{"type": "ma_cross"}]
        self.rules = [build_rule(s) for s in specs]
        self.entry_mode = self.params.get("entry_mode", "all")
        self.exit_mode = self.params.get("exit_mode", "any")
        self.position_pct = float(self.params.get("position_pct", 0.95))
        self.last_votes: list[int | None] = []

    def receive(self, state: MarketState) -> list[Order] | None:
        votes = [r.vote(state.price) for r in self.rules]
        self.last_votes = votes
        if any(v is None for v in votes):
            return None
        ready = [int(v) for v in votes if v is not None]
        held = self.position
        if held <= 0 and _combine(ready, 1, self.entry_mode):
            qty = self.qty_for(self.position_pct, state.price)
            return [self.buy(qty, state, f"TA entry votes={ready}")] if qty else None
        if held > 0 and _combine(ready, -1, self.exit_mode):
            return [self.sell(held, state, f"TA exit votes={ready}")]
        return None
