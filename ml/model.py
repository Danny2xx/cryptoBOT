"""Small, dependency-light ML model for the model-as-signal strategy (E3-US4, Epic 6).

Features are computed only from prices up to and including the current bar, and the
label is whether the *next* bar's return is positive, so nothing looks ahead.
The model is an L2-regularized logistic regression (numpy only). It is deliberately
simple: the BRD's goal is to prove the ML rails, not to find alpha, and a simple
model is much harder to overfit (BRD §12).
"""

import json
import math
from pathlib import Path
from typing import Any

import numpy as np

FEATURE_NAMES = ["ret_1", "ret_5", "ret_20", "vol_20", "zscore_20", "rsi_14"]
MIN_HISTORY = 21


def _window_features(W: np.ndarray) -> np.ndarray:
    """Features for each row of W, a (n, MIN_HISTORY) array of prices, oldest first.

    Row i uses only the prices in row i, so a feature never sees a later bar.
    """
    last = W[:, -1]
    logret = np.diff(np.log(W), axis=1)  # (n, 20)
    win20 = W[:, -20:]
    sd20 = win20.std(axis=1)
    z = np.divide(
        last - win20.mean(axis=1), sd20, out=np.zeros_like(last), where=sd20 > 0
    )
    d14 = np.diff(W[:, -15:], axis=1)
    gains = d14.clip(min=0).mean(axis=1)
    losses = (-d14).clip(min=0).mean(axis=1)
    rs = np.divide(gains, losses, out=np.zeros_like(gains), where=losses > 0)
    rsi = np.where(losses > 0, 1 - 1 / (1 + rs), 1.0)
    return np.column_stack(
        [
            logret[:, -1],
            np.log(last / W[:, -6]),
            np.log(last / W[:, -21]),
            logret[:, -20:].std(axis=1),
            z,
            rsi - 0.5,
        ]
    )


def features(prices: list[float] | np.ndarray) -> list[float] | None:
    """Feature vector for the last bar in ``prices`` (oldest first)."""
    p = np.asarray(prices[-MIN_HISTORY:], dtype=float)
    if len(p) < MIN_HISTORY or (p <= 0).any():
        return None
    return [float(v) for v in _window_features(p[None, :])[0]]


def dataset(prices: list[float]) -> tuple[np.ndarray, np.ndarray]:
    """(X, y) where y[i] = 1 if the bar after X[i]'s bar closed higher."""
    p = np.asarray(prices, dtype=float)
    n_feat = len(FEATURE_NAMES)
    if len(p) < MIN_HISTORY + 1 or (p <= 0).any():
        return np.empty((0, n_feat)), np.empty(0)
    W = np.lib.stride_tricks.sliding_window_view(p[:-1], MIN_HISTORY)
    X = _window_features(W)
    t = np.arange(MIN_HISTORY - 1, len(p) - 1)
    y = (p[t + 1] > p[t]).astype(float)
    return X, y


class LogisticModel:
    def __init__(self, l2: float = 1.0, lr: float = 0.1, epochs: int = 300):
        self.l2, self.lr, self.epochs = l2, lr, epochs
        n = len(FEATURE_NAMES)
        self.mean = np.zeros(n)
        self.std = np.ones(n)
        self.w = np.zeros(n)
        self.b = 0.0
        self.trained_on = 0

    def fit(self, X: np.ndarray, y: np.ndarray) -> "LogisticModel":
        if len(X) == 0:
            return self
        self.mean = X.mean(axis=0)
        self.std = X.std(axis=0)
        self.std[self.std == 0] = 1.0
        Z = (X - self.mean) / self.std
        w, b, n = np.zeros(Z.shape[1]), 0.0, len(y)
        for _ in range(self.epochs):
            p = 1 / (1 + np.exp(-(Z @ w + b)))
            err = p - y
            w -= self.lr * (Z.T @ err / n + self.l2 * w / n)
            b -= self.lr * err.mean()
        self.w, self.b, self.trained_on = w, float(b), n
        return self

    def predict_proba(self, x: list[float]) -> float:
        z = (np.asarray(x) - self.mean) / self.std
        s = float(z @ self.w + self.b)
        return 1 / (1 + math.exp(-max(min(s, 50.0), -50.0)))

    def to_dict(self) -> dict[str, Any]:
        return {
            "features": FEATURE_NAMES,
            "mean": self.mean.tolist(),
            "std": self.std.tolist(),
            "w": self.w.tolist(),
            "b": self.b,
            "l2": self.l2,
            "trained_on": self.trained_on,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "LogisticModel":
        if d.get("features") != FEATURE_NAMES:
            raise ValueError("model was trained on a different feature set")
        m = cls(l2=d.get("l2", 1.0))
        m.mean, m.std = np.array(d["mean"]), np.array(d["std"])
        m.w, m.b, m.trained_on = np.array(d["w"]), float(d["b"]), d["trained_on"]
        return m

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=2))

    @classmethod
    def load(cls, path: Path) -> "LogisticModel":
        return cls.from_dict(json.loads(path.read_text()))
