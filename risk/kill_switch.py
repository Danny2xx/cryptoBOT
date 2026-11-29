"""Global kill switch (E4-US3).

Tripping it stops every strategy and cancels open orders. It is a file on disk so
that any process (the CLI below, the risk manager, an operator over SSH) can trip
it, and the engine's watcher notices within ~0.25s (BRD NFR: <1s activation).

    python -m risk.kill_switch on --reason "manual halt" --operator daniel
    python -m risk.kill_switch status
    python -m risk.kill_switch off --operator daniel
"""

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "runtime" / "KILL_SWITCH"


class KillSwitch:
    """File-backed when ``path`` is given; purely in-memory otherwise (backtests)."""

    def __init__(self, path: Path | None = DEFAULT_PATH):
        self.path = path
        self._mem: dict[str, Any] | None = None

    def trip(self, reason: str, operator: str = "system") -> dict[str, Any]:
        info = {
            "active": True,
            "reason": reason,
            "operator": operator,
            "at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        }
        if self.path is None:
            self._mem = info
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(info))
        return info

    def active(self) -> bool:
        return self._mem is not None if self.path is None else self.path.exists()

    def info(self) -> dict[str, Any] | None:
        if self.path is None:
            return self._mem
        try:
            return json.loads(self.path.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            return (
                {"active": True, "reason": "unreadable kill file"}
                if (self.path.exists())
                else None
            )

    def reason(self) -> str:
        info = self.info()
        return str(info.get("reason", "")) if info else ""

    def clear(self) -> None:
        if self.path is None:
            self._mem = None
        elif self.path.exists():
            self.path.unlink()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Global kill switch")
    p.add_argument("action", choices=["on", "off", "status"])
    p.add_argument("--reason", default="manual halt")
    p.add_argument("--operator", default="operator")
    p.add_argument("--path", type=Path, default=DEFAULT_PATH)
    args = p.parse_args(argv)
    ks = KillSwitch(args.path)
    if args.action == "on":
        print("KILL SWITCH ACTIVE:", json.dumps(ks.trip(args.reason, args.operator)))
    elif args.action == "off":
        ks.clear()
        print(f"Kill switch cleared by {args.operator}. Restart the engine to resume.")
    else:
        print("ACTIVE: " + json.dumps(ks.info()) if ks.active() else "inactive")
    return 0


if __name__ == "__main__":
    sys.exit(main())
