"""Alpaca paper-trading adapter.

There is deliberately no way to construct a live client here.
"""

from datetime import datetime, timedelta
from typing import Any

from risk.pre_trade import AccountState
from strategies.ma200_trend import Bar


def _norm(symbol: str) -> str:
    return symbol.replace("/", "").upper()


class AlpacaPaperBroker:
    def __init__(self, key: str, secret: str):
        from alpaca.data.historical import CryptoHistoricalDataClient
        from alpaca.trading.client import TradingClient

        # alpaca-py returns `Model | dict` unions (raw-data mode); we never enable raw
        # mode, so treat the clients as Any rather than narrowing every call.
        self.trading: Any = TradingClient(key, secret, paper=True)
        self.data: Any = CryptoHistoricalDataClient(key, secret)

    def completed_daily_bars(
        self, symbol: str, now: datetime, lookback_days: int = 400
    ) -> list[Bar]:
        from alpaca.data.requests import CryptoBarsRequest
        from alpaca.data.timeframe import TimeFrame

        req = CryptoBarsRequest(
            symbol_or_symbols=symbol,
            timeframe=TimeFrame.Day,
            start=now - timedelta(days=lookback_days),
            end=now,
        )
        raw = self.data.get_crypto_bars(req).data.get(symbol, [])
        # Only candles that have fully closed: start + 1 day must be in the past.
        return [
            Bar(b.timestamp.date(), float(b.close), b.timestamp + timedelta(days=1))
            for b in raw
            if b.timestamp + timedelta(days=1) <= now
        ]

    def account(self) -> AccountState:
        a = self.trading.get_account()
        return AccountState(
            equity=float(a.equity), last_equity=float(a.last_equity), cash=float(a.cash)
        )

    def position_qty(self, symbol: str) -> float:
        for p in self.trading.get_all_positions():
            if _norm(p.symbol) == _norm(symbol):
                return float(p.qty)
        return 0.0

    def open_order_count(self, symbol: str) -> int:
        from alpaca.trading.enums import QueryOrderStatus
        from alpaca.trading.requests import GetOrdersRequest

        orders = self.trading.get_orders(GetOrdersRequest(status=QueryOrderStatus.OPEN))
        return sum(1 for o in orders if _norm(o.symbol) == _norm(symbol))

    def submit(
        self,
        symbol: str,
        side: str,
        client_order_id: str,
        notional: float | None = None,
        qty: float | None = None,
    ) -> str:
        from alpaca.trading.enums import OrderSide, TimeInForce
        from alpaca.trading.requests import MarketOrderRequest

        order = self.trading.submit_order(
            MarketOrderRequest(
                symbol=symbol,
                side=OrderSide.BUY if side == "BUY" else OrderSide.SELL,
                notional=notional,
                qty=qty,
                time_in_force=TimeInForce.GTC,
                client_order_id=client_order_id,
            )
        )
        return str(order.id)
