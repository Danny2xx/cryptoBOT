"""Prometheus metrics (E5-US2): latency, error rate, drawdown, feed staleness.

Scraped from http://<host>:<port>/metrics (default 9100). Each Metrics instance has
its own registry, so tests and backtests never collide with the live process.
"""

from prometheus_client import (
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    start_http_server,
)


class Metrics:
    def __init__(self, registry: CollectorRegistry | None = None):
        self.registry = registry or CollectorRegistry()
        r = self.registry
        self.events = Counter(
            "ctb_market_events_total", "Market events processed", ["pair"], registry=r
        )
        self.orders = Counter(
            "ctb_orders_total", "Orders sent to venue", ["strategy", "side"], registry=r
        )
        self.rejects = Counter(
            "ctb_risk_rejects_total",
            "Orders rejected by risk",
            ["strategy"],
            registry=r,
        )
        self.fills = Counter(
            "ctb_fills_total", "Fills", ["strategy", "side"], registry=r
        )
        self.errors = Counter(
            "ctb_errors_total", "Errors by component", ["component"], registry=r
        )
        self.latency = Histogram(
            "ctb_event_latency_seconds",
            "Market event -> orders handled",
            buckets=(0.001, 0.005, 0.01, 0.05, 0.1, 0.5, 1, 5),
            registry=r,
        )
        self.equity = Gauge("ctb_equity", "Equity (QUOTE)", ["strategy"], registry=r)
        self.drawdown = Gauge("ctb_drawdown", "Aggregate drawdown fraction", registry=r)
        self.exposure = Gauge("ctb_exposure", "Aggregate exposure (QUOTE)", registry=r)
        self.feed_age = Gauge(
            "ctb_feed_age_seconds",
            "Seconds since last feed update",
            ["feed"],
            registry=r,
        )
        self.halted = Gauge(
            "ctb_halted", "1 if the kill switch halted trading", registry=r
        )

    def serve(self, port: int) -> None:
        start_http_server(port, registry=self.registry)
