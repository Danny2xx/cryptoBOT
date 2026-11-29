"""python -m observability.status -- bot health, last run, and last decision."""

import sys
from datetime import datetime, timedelta, timezone

from engine.config import Config
from observability.journal import Journal


def main() -> int:
    cfg = Config()
    if not cfg.db_path.exists():
        print("No runs recorded yet.")
        return 1
    journal = Journal(cfg.db_path)
    last = journal.last_run()
    if last is None:
        print("No runs recorded yet.")
        return 1

    age = datetime.now(timezone.utc) - datetime.fromisoformat(last["run_at"])
    healthy = last["outcome"] != "ERROR" and age < timedelta(hours=30)
    print(f"Health:   {'OK' if healthy else 'NEEDS REVIEW'}")
    print(f"Paused:   {'YES' if cfg.pause_file.exists() else 'no'}")
    hours = age.total_seconds() / 3600
    print(f"Last run: {last['run_at']} ({hours:.1f}h ago), mode {last['mode']}")
    print(f"Decision: {last['outcome']} - {last['detail']}")
    print("\nRecent runs:")
    for r in journal.recent(10):
        bar_date, sig = r["bar_date"] or "-", r["signal"] or "-"
        print(
            f"  {r['run_at']}  {bar_date:10}  {sig:4}  {r['outcome']:9}  {r['detail']}"
        )
    return 0 if healthy else 1


if __name__ == "__main__":
    sys.exit(main())
