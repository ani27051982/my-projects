# Author: Animesh Kumar Dubey
"""Prometheus metrics and OpenTelemetry tracing for the route policy service."""

from __future__ import annotations

from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter
from prometheus_client import CollectorRegistry, Counter, Histogram

SERVICE_NAME = "corridor-route-policy"


class Metrics:
    """One registry per app, so tests and several apps in one process do not clash."""

    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        self.decisions = Counter(
            "corridor_route_decisions",
            "Routing decisions by mode and policy version",
            ["mode", "policy_version"],
            registry=self.registry,
        )
        self.explored = Counter(
            "corridor_route_explored", "Decisions that explored", registry=self.registry
        )
        self.no_route = Counter(
            "corridor_route_none_available", "Requests with no route left", registry=self.registry
        )
        self.outcomes = Counter(
            "corridor_route_outcomes",
            "Reported attempt outcomes by route and result",
            ["route_id", "result"],
            registry=self.registry,
        )
        self.reasons = Counter(
            "corridor_reason_codes",
            "Normalised failure reasons by ISO code and source",
            ["iso_code", "source", "needs_review"],
            registry=self.registry,
        )
        self.latency = Histogram(
            "corridor_route_decision_seconds",
            "Time to choose a route",
            buckets=(0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25),
            registry=self.registry,
        )


def setup_tracing(app: FastAPI, exporter: SpanExporter) -> TracerProvider:
    """Trace every request and export spans, with W3C trace context from the Java caller."""
    provider = TracerProvider(resource=Resource.create({"service.name": SERVICE_NAME}))
    provider.add_span_processor(BatchSpanProcessor(exporter))
    FastAPIInstrumentor.instrument_app(
        app, tracer_provider=provider, excluded_urls="healthz,metrics"
    )
    return provider


def otlp_exporter(endpoint: str) -> SpanExporter:
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    return OTLPSpanExporter(endpoint=endpoint.rstrip("/") + "/v1/traces")


tracer = trace.get_tracer(SERVICE_NAME)
