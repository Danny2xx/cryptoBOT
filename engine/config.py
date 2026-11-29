import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Config:
    symbol: str = "BTC/USD"
    ma_length: int = 200
    entry_pct: float = 0.01  # buy when close >= MA * (1 + entry_pct)
    exit_pct: float = 0.03  # sell when close <= MA * (1 - exit_pct)
    position_pct: float = 0.10  # max position size as a fraction of equity
    daily_loss_limit_pct: float = (
        0.02  # block new buys if equity is down this much vs. yesterday
    )
    max_bar_age_hours: float = (
        26  # latest completed candle must have closed within this window
    )
    strategy_version: str = "ma200-v1"
    db_path: Path = ROOT / "runtime" / "journal.db"
    pause_file: Path = ROOT / "PAUSE"


def load_credentials() -> tuple[str, str]:
    """Paper API credentials come from the environment or a local .env, never code."""
    try:
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env")
    except ImportError:
        pass
    key = os.environ.get("ALPACA_API_KEY")
    secret = os.environ.get("ALPACA_SECRET_KEY")
    if not key or not secret:
        raise RuntimeError(
            "Set ALPACA_API_KEY and ALPACA_SECRET_KEY (paper credentials) "
            "in the environment or .env"
        )
    return key, secret
