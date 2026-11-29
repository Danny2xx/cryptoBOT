from dataclasses import dataclass

from engine.config import Config
from strategies.ma200_trend import Signal


@dataclass(frozen=True)
class AccountState:
    equity: float
    last_equity: float  # equity at the previous trading day's close
    cash: float


def pre_trade_blocks(
    signal: Signal, acct: AccountState, open_orders: int, paused: bool, cfg: Config
) -> list[str]:
    """Return the reasons an order must not be placed. Empty list = clear to go."""
    blocks = []
    if paused:
        blocks.append("system paused (PAUSE file present)")
    if open_orders:
        blocks.append(f"{open_orders} open order(s) already pending for {cfg.symbol}")
    if signal.action == "BUY":
        if acct.last_equity > 0:
            change = (acct.equity - acct.last_equity) / acct.last_equity
            if change <= -cfg.daily_loss_limit_pct:
                blocks.append(f"daily loss limit hit ({change:.2%})")
        notional = buy_notional(acct, cfg)
        if notional > acct.cash:
            blocks.append(
                f"insufficient cash: need {notional:.2f}, have {acct.cash:.2f}"
            )
        if notional < 1:
            blocks.append("order size below $1 minimum")
    return blocks


def buy_notional(acct: AccountState, cfg: Config) -> float:
    return round(acct.equity * cfg.position_pct, 2)
