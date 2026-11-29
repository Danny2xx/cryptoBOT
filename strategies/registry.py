"""Name -> strategy class, so config files can select strategies by type."""

from typing import Any

from strategies.base import Strategy
from strategies.baselines import BuyAndHold, NoOp
from strategies.ml_signal import MLSignalStrategy
from strategies.range_rule import RangeStrategy
from strategies.ta_signal import TASignalStrategy

STRATEGIES: dict[str, type[Strategy]] = {
    "noop": NoOp,
    "buy_and_hold": BuyAndHold,
    "range": RangeStrategy,
    "ta": TASignalStrategy,
    "ml": MLSignalStrategy,
}


def build(spec: dict[str, Any]) -> Strategy:
    """Build from a config entry: {type, name, pair, params}."""
    kind = spec["type"]
    if kind not in STRATEGIES:
        raise ValueError(f"unknown strategy type {kind!r}; choose {sorted(STRATEGIES)}")
    return STRATEGIES[kind](spec["name"], spec["pair"], spec.get("params", {}))
