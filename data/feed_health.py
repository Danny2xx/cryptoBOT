"""Data-feed health (E2-US4): last-update timestamp per feed, stale after 30s."""

import time


class FeedMonitor:
    def __init__(self, stale_after: float = 30.0, clock=time.monotonic):
        self.stale_after = stale_after
        self.clock = clock
        self.last: dict[str, float] = {}
        self.last_wall: dict[str, float] = {}
        self.alerted: set[str] = set()

    def register(self, feed: str) -> None:
        self.last.setdefault(feed, self.clock())

    def update(self, feed: str) -> None:
        self.last[feed] = self.clock()
        self.last_wall[feed] = time.time()

    def age(self, feed: str) -> float:
        return self.clock() - self.last.get(feed, float("-inf"))

    def ages(self) -> dict[str, float]:
        return {f: self.age(f) for f in self.last}

    def check(self) -> tuple[list[str], list[str]]:
        """Returns (newly_stale, recovered) since the previous call."""
        stale = {f for f in self.last if self.age(f) > self.stale_after}
        newly = sorted(stale - self.alerted)
        recovered = sorted(self.alerted - stale)
        self.alerted = stale
        return newly, recovered

    def snapshot(self) -> dict[str, dict[str, float | bool | None]]:
        return {
            f: {
                "age_seconds": round(self.age(f), 2),
                "stale": self.age(f) > self.stale_after,
                "last_update_unix": self.last_wall.get(f),
            }
            for f in self.last
        }
