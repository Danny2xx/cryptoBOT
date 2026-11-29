from dataclasses import dataclass
from datetime import date, datetime

from engine.config import Config


class InsufficientData(Exception):
    pass


@dataclass(frozen=True)
class Bar:
    day: date
    close: float
    closed_at: datetime | None = None


@dataclass(frozen=True)
class Signal:
    bar_date: date
    close: float
    ma: float
    action: str  # BUY, SELL or HOLD
    reason: str


def evaluate(bars: list[Bar], has_position: bool, cfg: Config) -> Signal:
    """Apply the rules of strategies/pine/btc_200ma.pine to completed daily bars.

    Bars are oldest first.
    """
    if len(bars) < cfg.ma_length:
        raise InsufficientData(f"need {cfg.ma_length} completed bars, got {len(bars)}")
    last = bars[-1]
    ma = sum(b.close for b in bars[-cfg.ma_length :]) / cfg.ma_length
    upper = ma * (1 + cfg.entry_pct)
    lower = ma * (1 - cfg.exit_pct)

    if not has_position and last.close >= upper:
        return Signal(
            last.day,
            last.close,
            ma,
            "BUY",
            f"close {last.close:.2f} >= entry band {upper:.2f}",
        )
    if has_position and last.close <= lower:
        return Signal(
            last.day,
            last.close,
            ma,
            "SELL",
            f"close {last.close:.2f} <= exit band {lower:.2f}",
        )
    state = "in position" if has_position else "flat"
    return Signal(
        last.day,
        last.close,
        ma,
        "HOLD",
        f"{state}; close {last.close:.2f}, bands {lower:.2f}-{upper:.2f}",
    )
