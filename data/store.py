"""Persistence to TimescaleDB (ADR 0001): market ticks, candles and engine events.

``market_ticks`` and ``candles`` are hypertables. ``events`` keeps every signal,
risk decision, order, fill and halt as JSONB, keyed by trace ID.
"""

import json
import os
from typing import Any

from data.market_state import MarketState
from observability.events import Event

SCHEMA = [
    "CREATE EXTENSION IF NOT EXISTS timescaledb",
    """CREATE TABLE IF NOT EXISTS market_ticks (
        ts TIMESTAMPTZ NOT NULL, venue TEXT NOT NULL, pair TEXT NOT NULL,
        price DOUBLE PRECISION NOT NULL, liquidity DOUBLE PRECISION,
        source TEXT, block BIGINT)""",
    "SELECT create_hypertable('market_ticks', 'ts', if_not_exists => TRUE)",
    """CREATE TABLE IF NOT EXISTS candles (
        ts TIMESTAMPTZ NOT NULL, venue TEXT NOT NULL, pair TEXT NOT NULL,
        bar_seconds INTEGER NOT NULL, open DOUBLE PRECISION, high DOUBLE PRECISION,
        low DOUBLE PRECISION, close DOUBLE PRECISION NOT NULL,
        liquidity DOUBLE PRECISION,
        PRIMARY KEY (venue, pair, bar_seconds, ts))""",
    "SELECT create_hypertable('candles', 'ts', if_not_exists => TRUE)",
    """CREATE TABLE IF NOT EXISTS events (
        ts TIMESTAMPTZ NOT NULL, kind TEXT NOT NULL, trace_id TEXT,
        data JSONB NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS events_kind_ts ON events (kind, ts DESC)",
]


def connect_from_env() -> Any:
    import psycopg2

    return psycopg2.connect(
        host=os.environ.get("POSTGRES_HOST", "localhost"),
        port=os.environ.get("POSTGRES_PORT", "5432"),
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
        dbname=os.environ["POSTGRES_DB"],
        connect_timeout=5,
    )


class TimescaleStore:
    """Also an EventSink, so it can be added to the engine's CompositeSink."""

    def __init__(self, conn: Any):
        self.conn = conn
        self.conn.autocommit = True
        with self.conn.cursor() as cur:
            for stmt in SCHEMA:
                cur.execute(stmt)

    def write_tick(self, s: MarketState) -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                "INSERT INTO market_ticks VALUES (%s,%s,%s,%s,%s,%s,%s)",
                (
                    s.timestamp,
                    s.venue,
                    s.pair,
                    s.price,
                    s.liquidity,
                    s.source,
                    s.extra.get("block"),
                ),
            )

    def write_candle(self, s: MarketState, bar_seconds: int) -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                "INSERT INTO candles VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                "ON CONFLICT DO NOTHING",
                (
                    s.timestamp,
                    s.venue,
                    s.pair,
                    bar_seconds,
                    s.open,
                    s.high,
                    s.low,
                    s.price,
                    s.liquidity,
                ),
            )

    def emit(self, event: Event) -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                "INSERT INTO events VALUES (%s,%s,%s,%s)",
                (
                    event.ts,
                    event.kind,
                    event.trace_id,
                    json.dumps(event.data, default=str),
                ),
            )
