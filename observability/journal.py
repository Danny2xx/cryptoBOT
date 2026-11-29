import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_at TEXT NOT NULL,
    mode TEXT NOT NULL,
    strategy_version TEXT NOT NULL,
    symbol TEXT NOT NULL,
    bar_date TEXT,
    close REAL,
    ma REAL,
    signal TEXT,
    outcome TEXT NOT NULL,
    detail TEXT,
    notional REAL,
    qty REAL,
    client_order_id TEXT,
    order_id TEXT
);
"""


class Journal:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def record(self, **fields) -> None:
        fields.setdefault(
            "run_at", datetime.now(timezone.utc).isoformat(timespec="seconds")
        )
        if "bar_date" in fields and fields["bar_date"] is not None:
            fields["bar_date"] = str(fields["bar_date"])
        cols = ", ".join(fields)
        marks = ", ".join("?" for _ in fields)
        self.conn.execute(
            f"INSERT INTO runs ({cols}) VALUES ({marks})", list(fields.values())
        )
        self.conn.commit()

    def already_submitted(self, client_order_id: str) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM runs WHERE client_order_id = ? AND outcome = 'SUBMITTED'",
            (client_order_id,),
        ).fetchone()
        return row is not None

    def last_run(self):
        return self.conn.execute(
            "SELECT * FROM runs ORDER BY id DESC LIMIT 1"
        ).fetchone()

    def recent(self, n: int = 10):
        return self.conn.execute(
            "SELECT * FROM runs ORDER BY id DESC LIMIT ?", (n,)
        ).fetchall()
