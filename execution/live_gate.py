"""Live trading is an explicit, deliberate switch (E4-US1).

All three are required, every time the engine starts in live mode:
    1. LIVE_ENABLED=true in the environment
    2. an operator ID (--operator, or OPERATOR_ID)
    3. the operator typing the exact phrase ``GO LIVE <operator>``
The authorization is logged with timestamp and operator ID. The DEX executor
refuses to construct without a ``LiveAuthorization``, so live trading cannot be
reached by accident from any other code path.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Mapping

from observability.events import Event, EventSink


class LiveNotAuthorized(RuntimeError):
    pass


@dataclass(frozen=True)
class LiveAuthorization:
    operator: str
    at: str


def confirmation_phrase(operator: str) -> str:
    return f"GO LIVE {operator}"


def authorize_live(
    env: Mapping[str, str],
    operator: str | None,
    confirm: Callable[[str], str],
    events: EventSink,
) -> LiveAuthorization:
    if env.get("LIVE_ENABLED", "").strip().lower() != "true":
        raise LiveNotAuthorized("LIVE_ENABLED is not 'true'; refusing live mode")
    operator = (operator or env.get("OPERATOR_ID", "")).strip()
    if not operator:
        raise LiveNotAuthorized("an operator ID is required for live mode")
    phrase = confirmation_phrase(operator)
    typed = confirm(f"Type '{phrase}' to enable LIVE trading with real funds: ")
    if typed.strip() != phrase:
        raise LiveNotAuthorized("confirmation phrase did not match; staying offline")
    auth = LiveAuthorization(
        operator, datetime.now(timezone.utc).isoformat(timespec="seconds")
    )
    events.emit(Event("live_enabled", {"operator": operator, "at": auth.at}))
    return auth
