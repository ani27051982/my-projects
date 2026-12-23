"""Prometheus metrics shared by the Python services."""
# Author: Animesh Kumar Dubey
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram


class Metrics:
    def __init__(self, service: str) -> None:
        self.registry = CollectorRegistry()
        self.events = Counter("crewops_events_total", "Events handled", ["service", "topic", "outcome"],
                              registry=self.registry)
        self.latency = Histogram("crewops_step_seconds", "Step latency", ["service", "step"], registry=self.registry)
        self.gauge = Gauge("crewops_value", "Latest value of a named quantity", ["service", "name"],
                           registry=self.registry)
        self.service = service

    def count(self, topic: str, outcome: str = "ok") -> None:
        self.events.labels(self.service, topic, outcome).inc()

    def observe(self, step: str, seconds: float) -> None:
        self.latency.labels(self.service, step).observe(seconds)

    def set(self, name: str, value: float) -> None:
        self.gauge.labels(self.service, name).set(value)
