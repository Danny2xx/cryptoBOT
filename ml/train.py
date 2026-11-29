"""Train the ML signal model offline, with a held-out test period.

    python -m ml.train --data runtime/history/ETHUSDC_1d.csv --test-frac 0.25

Fits on the first part of history, reports accuracy on the untouched last part
(walk-forward split, never shuffled: BRD §12 overfitting guard), then saves the
model for ``ml.server`` or ``params.model_path``.
"""

import argparse
import sys
from pathlib import Path

from data.history import load_csv
from ml.model import LogisticModel, dataset


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Train the ML signal model")
    p.add_argument("--data", type=Path, required=True)
    p.add_argument("--out", type=Path, default=Path("runtime/models/ml_logit.json"))
    p.add_argument("--test-frac", type=float, default=0.25)
    p.add_argument("--l2", type=float, default=1.0)
    a = p.parse_args(argv)

    prices = [s.price for s in load_csv(a.data, "csv", "X/Y")]
    split = int(len(prices) * (1 - a.test_frac))
    X_tr, y_tr = dataset(prices[:split])
    X_te, y_te = dataset(prices[split:])
    model = LogisticModel(l2=a.l2).fit(X_tr, y_tr)

    def acc(X, y) -> float:
        if not len(y):
            return float("nan")
        hits = sum(
            (model.predict_proba(list(x)) >= 0.5) == bool(t) for x, t in zip(X, y)
        )
        return hits / len(y)

    base = max(y_te.mean(), 1 - y_te.mean()) if len(y_te) else float("nan")
    print(f"train samples {len(y_tr)}, accuracy {acc(X_tr, y_tr):.3f}")
    print(
        f"test  samples {len(y_te)}, accuracy {acc(X_te, y_te):.3f} "
        f"(always-majority baseline {base:.3f})"
    )
    model.save(a.out)
    print(f"saved {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
