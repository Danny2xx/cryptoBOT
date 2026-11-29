"""Event sinks: where the engine reports signals, orders, fills, rejects and halts.

The engine emits to one sink; ``CompositeSink`` fans out to the JSON log, the
in-memory buffer the dashboard reads, the database and the Redis event bus.
"""

import json
import logging
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol

from observability.logs import trace_id

ALERT_KINDS = {"risk_reject", "halt", "order_error", "strategy_error", "feed_stale"}
ALERT_KINDS |= {"reconcile_mismatch", "live_enabled"}


@dataclass(frozen=True)
class Event:
    kind: str
    data: dict[str, Any]
    trace_id: str = field(default_factory=trace_id)
    ts: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(
            timespec="milliseconds"
        )
    )

    @property
    def is_alert(self) -> bool:
        return self.kind in ALERT_KINDS

    def to_dict(self) -> dict[str, Any]:
        return {
            "ts": self.ts,
            "kind": self.kind,
            "trace_id": self.trace_id,
            **self.data,
        }


class EventSink(Protocol):
    def emit(self, event: Event) -> None: ...


class MemorySink:
    """Keeps the most recent events (all kinds, and per kind) for the dashboard."""

    def __init__(self, maxlen: int = 500):
        self.all: deque[Event] = deque(maxlen=maxlen)
        self.by_kind: dict[str, deque[Event]] = {}
        self.maxlen = maxlen

    def emit(self, event: Event) -> None:
        self.all.append(event)
        self.by_kind.setdefault(event.kind, deque(maxlen=self.maxlen)).append(event)

    def recent(self, kind: str | None = None, n: int = 50) -> list[dict[str, Any]]:
        src = self.all if kind is None else self.by_kind.get(kind, deque())
        return [e.to_dict() for e in list(src)[-n:]][::-1]


class LogSink:
    def __init__(self, name: str = "ctb.events"):
        self.log = logging.getLogger(name)

    def emit(self, event: Event) -> None:
        level = logging.WARNING if event.is_alert else logging.INFO
        self.log.log(
            level, event.kind, extra={"trace_id": event.trace_id, "fields": event.data}
        )


class RedisSink:
    """Publishes every event on the Redis event bus (ADR 0001), channel ctb.<kind>."""

    def __init__(self, client: Any, prefix: str = "ctb"):
        self.client = client
        self.prefix = prefix

    def emit(self, event: Event) -> None:
        payload = json.dumps(event.to_dict(), default=str)
        self.client.publish(f"{self.prefix}.{event.kind}", payload)


class CompositeSink:
    def __init__(self, *sinks: EventSink):
        self.sinks = list(sinks)
        self.log = logging.getLogger("ctb.events")

    def emit(self, event: Event) -> None:
        for s in self.sinks:
            try:
                s.emit(event)
            except Exception:  # a broken sink must never stop trading or halting
                self.log.exception("event sink %s failed", type(s).__name__)


class NullSink:
    def emit(self, event: Event) -> None:
        pass
