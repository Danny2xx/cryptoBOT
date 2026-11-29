"""Structured JSON logs with trace IDs (E5-US2).

Every market event the engine processes gets a trace ID; every signal, risk
decision, order, fill and halt logged while handling it carries the same ID, so
one grep reconstructs exactly why a trade happened.
"""

import contextvars
import json
import logging
import sys
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

_trace: contextvars.ContextVar[str] = contextvars.ContextVar("trace_id", default="-")


def trace_id() -> str:
    return _trace.get()


@contextmanager
def new_trace(tid: str | None = None) -> Iterator[str]:
    token = _trace.set(tid or uuid.uuid4().hex[:16])
    try:
        yield _trace.get()
    finally:
        _trace.reset(token)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(
                timespec="milliseconds"
            ),
            "level": record.levelname,
            "logger": record.name,
            "trace_id": getattr(record, "trace_id", trace_id()),
            "msg": record.getMessage(),
        }
        fields = getattr(record, "fields", None)
        if fields:
            out.update(fields)
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, default=str)


def setup(level: str = "INFO", stream: Any = None) -> None:
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
