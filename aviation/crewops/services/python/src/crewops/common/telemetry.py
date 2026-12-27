"""Prometheus metrics shared by the Python services."""

# Author: Animesh Kumar Dubey
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

# Up to twice the solver's 60 s deadline: the library's own limits end at 10 s, and a quantile never reads above
# the largest limit, so an alert for 60 s could not fire.
STEP_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 20.0, 30.0, 45.0, 60.0, 90.0, 120.0)


class Metrics:
    def __init__(self, service: str) -> None:
        self.registry = CollectorRegistry()
        self.events = Counter(
            "crewops_events_total", "Events handled", ["service", "topic", "outcome"], registry=self.registry
        )
        self.latency = Histogram(
            "crewops_step_seconds",
            "Step latency",
            ["service", "step"],
            buckets=STEP_BUCKETS,
            registry=self.registry,
        )
        self.gauge = Gauge(
            "crewops_value", "Latest value of a named quantity", ["service", "name"], registry=self.registry
        )
        self.breaker = Gauge(
            "crewops_circuit_breaker_state",
            "Circuit breaker state: 0 closed, 1 open, 2 half-open",
            ["service", "breaker"],
            registry=self.registry,
        )
        self.rejections = Counter(
            "crewops_resilience_rejected_total",
            "Calls refused by a resilience guard",
            ["service", "guard", "name"],
            registry=self.registry,
        )
        self.retries = Counter(
            "crewops_resilience_retries_total", "Retried attempts", ["service", "name"], registry=self.registry
        )
        self.service = service

    def count(self, topic: str, outcome: str = "ok", n: int = 1) -> None:
        """n=0 shows the series before the first event; without it `increase()` misses the step from nothing to 1."""
        self.events.labels(self.service, topic, outcome).inc(n)

    def observe(self, step: str, seconds: float) -> None:
        self.latency.labels(self.service, step).observe(seconds)

    def set(self, name: str, value: float) -> None:
        self.gauge.labels(self.service, name).set(value)

    def breaker_state(self, name: str, state: int) -> None:
        self.breaker.labels(self.service, name).set(state)

    def rejected(self, guard: str, name: str) -> None:
        self.rejections.labels(self.service, guard, name).inc()

    def retried(self, name: str) -> None:
        self.retries.labels(self.service, name).inc()
