"""ML-driven strategy (E3-US4 / E6-US2): model output becomes a target position.

The model only produces a probability; this class turns it into orders, and those
orders go through the same risk manager as every other strategy. A broken or
overconfident model can therefore never exceed the risk limits.

Where predictions come from (first match wins):
    params.server_url  -> remote model server (ml/server.py, E6-US1)
    params.model_path  -> a pre-trained model file (ml/train.py)
    otherwise          -> walk-forward: retrain every ``retrain_every`` bars on the
                          trailing ``train_window`` bars it has already seen

params:
    enter_above (0.55), exit_below (0.45), position_pct (0.5),
    train_window (500), min_train (200), retrain_every (50), l2 (1.0)
"""

import json
import urllib.request
from pathlib import Path
from typing import Protocol

from data.market_state import MarketState
from execution.orders import Order
from ml.model import LogisticModel, dataset, features
from strategies.base import Strategy


class Predictor(Protocol):
    def predict_proba(self, x: list[float]) -> float: ...


class HttpPredictor:
    """Client for ml/server.py. Kept separate from the trading loop (E6-US1)."""

    def __init__(self, url: str, timeout: float = 2.0):
        self.url = url.rstrip("/") + "/predict"
        self.timeout = timeout

    def predict_proba(self, x: list[float]) -> float:
        body = json.dumps({"features": x}).encode()
        req = urllib.request.Request(
            self.url, body, {"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # nosec B310
            return float(json.loads(resp.read())["probability"])


class MLSignalStrategy(Strategy):
    needs_warmup = True

    def __init__(self, name, pair, params=None, predictor: Predictor | None = None):
        super().__init__(name, pair, params)
        p = self.params
        self.enter_above = float(p.get("enter_above", 0.55))
        self.exit_below = float(p.get("exit_below", 0.45))
        self.position_pct = float(p.get("position_pct", 0.5))
        self.train_window = int(p.get("train_window", 500))
        self.min_train = int(p.get("min_train", 200))
        self.retrain_every = int(p.get("retrain_every", 50))
        self.l2 = float(p.get("l2", 1.0))
        self.prices: list[float] = []
        self.last_prob: float | None = None
        self.walk_forward = False
        self._since_train = 0
        if predictor is not None:
            self.predictor: Predictor | None = predictor
        elif p.get("server_url"):
            self.predictor = HttpPredictor(p["server_url"])
        elif p.get("model_path"):
            self.predictor = LogisticModel.load(Path(p["model_path"]))
        else:
            self.predictor = None
            self.walk_forward = True

    def _maybe_retrain(self) -> None:
        if not self.walk_forward:
            return
        self._since_train += 1
        due = self.predictor is None or self._since_train >= self.retrain_every
        if due and len(self.prices) >= self.min_train:
            X, y = dataset(self.prices[-self.train_window :])
            if len(y) and 0 < y.mean() < 1:
                self.predictor = LogisticModel(l2=self.l2).fit(X, y)
                self._since_train = 0

    def receive(self, state: MarketState) -> list[Order] | None:
        self.prices.append(state.price)
        self.prices = self.prices[-max(self.train_window, 50) :]
        self._maybe_retrain()
        x = features(self.prices)
        if self.predictor is None or x is None:
            return None
        prob = self.predictor.predict_proba(x)
        self.last_prob = prob
        held = self.position
        if held <= 0 and prob >= self.enter_above:
            qty = self.qty_for(self.position_pct, state.price)
            return [self.buy(qty, state, f"ML p_up={prob:.3f}")] if qty else None
        if held > 0 and prob <= self.exit_below:
            return [self.sell(held, state, f"ML p_up={prob:.3f}")]
        return None
