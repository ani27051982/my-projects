# Author: Animesh Kumar Dubey
"""OpenTelemetry tracing and metrics, exported over OTLP/HTTP only when configured.

Instruments are created through the global OpenTelemetry API, so they are no-ops until
``configure_telemetry`` installs SDK providers (which it does only when
``OTEL_EXPORTER_OTLP_ENDPOINT`` is set).
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import FastAPI
from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import SERVICE_NAME, Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

INSTRUMENTATION_NAME = "commerce.agents"
ENDPOINT_ENV = "OTEL_EXPORTER_OTLP_ENDPOINT"

_meter = metrics.get_meter(INSTRUMENTATION_NAME)
analyses_total = _meter.create_counter(
    "commerce_analyses_total",
    unit="1",
    description="Completed disruption analyses by result status.",
)
analysis_model_calls = _meter.create_histogram(
    "commerce_analysis_model_calls",
    unit="1",
    description="Model calls used by one completed disruption analysis.",
)


def configure_telemetry(app: FastAPI, service_name: str = "commerce-agent-service") -> bool:
    """Install OTLP trace and metric pipelines and instrument FastAPI; no-op without endpoint."""
    if not os.getenv(ENDPOINT_ENV, "").strip():
        return False
    resource = Resource.create({SERVICE_NAME: service_name})
    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(tracer_provider)
    meter_provider = MeterProvider(
        resource=resource,
        metric_readers=[PeriodicExportingMetricReader(OTLPMetricExporter())],
    )
    metrics.set_meter_provider(meter_provider)
    FastAPIInstrumentor.instrument_app(
        app, tracer_provider=tracer_provider, meter_provider=meter_provider
    )
    return True


@contextmanager
def analysis_span(workflow_run_id: str) -> Iterator[trace.Span]:
    """Span around one analysis; failures are recorded on the span and re-raised."""
    tracer = trace.get_tracer(INSTRUMENTATION_NAME)
    with tracer.start_as_current_span(
        "agent.analysis", attributes={"workflow_run_id": workflow_run_id}
    ) as span:
        yield span


def record_analysis(span: trace.Span, status: str, model_calls: int) -> None:
    """Annotate the analysis span and record the analysis counters."""
    span.set_attribute("status", status)
    span.set_attribute("model_calls", model_calls)
    analyses_total.add(1, {"status": status})
    analysis_model_calls.record(model_calls, {"status": status})
