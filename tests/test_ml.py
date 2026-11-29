"""E3-US4, E6-US1, E6-US2: ML signal, walk-forward, model server, same risk rails."""

import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer

import numpy as np
import pytest

from data.history import synthetic
from ml import server
from ml.model import FEATURE_NAMES, MIN_HISTORY, LogisticModel, dataset, features
from strategies.ml_signal import HttpPredictor, MLSignalStrategy
from tests.helpers import LOOSE, make_engine, ms
from risk.manager import RiskLimits


def test_features_need_history_and_are_finite():
    assert features([100.0] * (MIN_HISTORY - 1)) is None
    x = features([100 + i for i in range(30)])
    assert x is not None and len(x) == len(FEATURE_NAMES)
    assert all(np.isfinite(x))


def test_dataset_labels_are_next_bar_direction():
    prices = [100 + (i % 2) for i in range(40)]  # alternating up/down
    X, y = dataset(prices)
    t0 = MIN_HISTORY - 1
    assert y[0] == (1.0 if prices[t0 + 1] > prices[t0] else 0.0)
    assert len(X) == len(prices) - MIN_HISTORY


def test_features_ignore_future_prices():
    prices = [100 + i for i in range(40)]
    a = features(prices[:30])
    b = features(prices[:30] + [1e6])[:]  # appending a future bar changes nothing
    assert features(prices[:30]) == a and a != b


def test_logistic_learns_separable_signal_and_roundtrips(tmp_path):
    rng = np.random.default_rng(0)
    X = rng.normal(size=(400, len(FEATURE_NAMES)))
    y = (X[:, 0] > 0).astype(float)
    m = LogisticModel(l2=0.1, epochs=500).fit(X, y)
    acc = np.mean([(m.predict_proba(list(x)) >= 0.5) == t for x, t in zip(X, y)])
    assert acc > 0.9
    m.save(tmp_path / "m.json")
    m2 = LogisticModel.load(tmp_path / "m.json")
    assert m2.predict_proba(list(X[0])) == pytest.approx(m.predict_proba(list(X[0])))


def test_model_rejects_other_feature_set():
    d = LogisticModel().to_dict()
    d["features"] = ["x"]
    with pytest.raises(ValueError):
        LogisticModel.from_dict(d)


class Const:
    def __init__(self, p):
        self.p = p

    def predict_proba(self, x):
        return self.p


def test_ml_strategy_enters_on_high_probability_and_exits_on_low():
    strat = MLSignalStrategy("ml", "WETH/USDC", {"position_pct": 0.5}, Const(0.9))
    eng, _ = make_engine([strat])
    for i in range(MIN_HISTORY + 2):
        eng.on_market_state(ms(100 + i, i))
    assert eng.portfolio.books["ml"].position("WETH/USDC") > 0
    strat.predictor = Const(0.1)
    for i in range(MIN_HISTORY + 2, MIN_HISTORY + 5):
        eng.on_market_state(ms(100, i))
    assert eng.portfolio.books["ml"].position("WETH/USDC") == 0


def test_ml_orders_go_through_risk_manager():
    """E6-US2: an overconfident model cannot exceed the position limit."""
    strat = MLSignalStrategy("ml", "WETH/USDC", {"position_pct": 1.0}, Const(0.99))
    limits = RiskLimits(**{**LOOSE.__dict__, "max_position_pct": 0.25})
    eng, sink = make_engine([strat], limits=limits)
    for i in range(MIN_HISTORY + 3):
        eng.on_market_state(ms(100, i))
    assert eng.portfolio.books["ml"].trades == 0
    assert sink.recent("risk_reject")


def test_walk_forward_trains_only_after_min_train():
    strat = MLSignalStrategy("ml", "WETH/USDC", {"min_train": 60, "retrain_every": 10})
    eng, _ = make_engine([strat])
    states = synthetic(n=120, seed=3)
    for s in states[:59]:
        eng.on_market_state(s)
    assert strat.predictor is None
    for s in states[59:]:
        eng.on_market_state(s)
    assert isinstance(strat.predictor, LogisticModel)
    assert strat.predictor.trained_on <= 120


def test_model_server_and_http_predictor(tmp_path):
    rng = np.random.default_rng(1)
    X = rng.normal(size=(50, len(FEATURE_NAMES)))
    model = LogisticModel().fit(X, (X[:, 1] > 0).astype(float))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(model))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}"
    try:
        p = HttpPredictor(url).predict_proba(list(X[0]))
        assert p == pytest.approx(model.predict_proba(list(X[0])))
        with urllib.request.urlopen(url + "/health") as r:
            assert json.loads(r.read())["ok"] is True
        bad = urllib.request.Request(
            url + "/predict", b'{"features": [1]}', {"Content-Type": "application/json"}
        )
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(bad)
    finally:
        srv.shutdown()


def test_ml_strategy_loads_model_file(tmp_path):
    m = LogisticModel()
    m.save(tmp_path / "m.json")
    s = MLSignalStrategy("ml", "A/B", {"model_path": str(tmp_path / "m.json")})
    assert isinstance(s.predictor, LogisticModel) and not s.walk_forward
    s2 = MLSignalStrategy("ml", "A/B", {"server_url": "http://x"})
    assert isinstance(s2.predictor, HttpPredictor)
