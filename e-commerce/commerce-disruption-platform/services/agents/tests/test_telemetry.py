# Author: Animesh Kumar Dubey
"""OpenTelemetry wiring: disabled by default, spans and metrics when providers exist."""

from __future__ import annotations

import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry import metrics, trace
from opentelemetry.metrics import _internal as metrics_internal
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import (
    InMemoryMetricReader,
    MetricExporter,
    MetricExportResult,
)
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.util._once import Once

import app.telemetry as telemetry


def _reset_globals() -> None:
    """OpenTelemetry allows one global provider per process; tests need a fresh one each."""
    trace._TRACER_PROVIDER_SET_ONCE = Once()
    trace._TRACER_PROVIDER = None
    metrics_internal._METER_PROVIDER_SET_ONCE = Once()
    metrics_internal._METER_PROVIDER = None


@pytest.fixture
def otel():
    _reset_globals()
    spans = InMemorySpanExporter()
    tracer_provider = TracerProvider()
    tracer_provider.add_span_processor(SimpleSpanProcessor(spans))
    trace.set_tracer_provider(tracer_provider)
    reader = InMemoryMetricReader()
    meter_provider = MeterProvider(metric_readers=[reader])
    metrics.set_meter_provider(meter_provider)
    yield spans, reader
    tracer_provider.shutdown()
    meter_provider.shutdown()
    _reset_globals()


def test_configure_is_disabled_without_an_endpoint(monkeypatch):
    monkeypatch.delenv(telemetry.ENDPOINT_ENV, raising=False)
    application = FastAPI()
    assert telemetry.configure_telemetry("unit-service", application) is False
    assert not getattr(application, "_is_instrumented_by_opentelemetry", False)
    telemetry.record_investigation("DONE", 3, 1.5)  # A no-op, not an error.
    telemetry.shut_down()


class RecordingSpanExporter(InMemorySpanExporter):
    instances: list[RecordingSpanExporter] = []

    def __init__(self, *args, **kwargs):
        super().__init__()
        RecordingSpanExporter.instances.append(self)


class RecordingMetricExporter(MetricExporter):
    instances: list[RecordingMetricExporter] = []

    def __init__(self, *args, **kwargs):
        super().__init__()
        self.batches = []
        RecordingMetricExporter.instances.append(self)

    def export(self, metrics_data, timeout_millis=10_000, **kwargs):
        self.batches.append(metrics_data)
        return MetricExportResult.SUCCESS

    def force_flush(self, timeout_millis=10_000):
        return True

    def shutdown(self, timeout_millis=30_000, **kwargs):
        return None


class RecordingLogExporter:
    instances: list[RecordingLogExporter] = []

    def __init__(self, *args, **kwargs):
        self.lines = []
        RecordingLogExporter.instances.append(self)

    def export(self, batch):
        self.lines += [(item.log_record.body, item.log_record.trace_id) for item in batch]

    def shutdown(self):
        return None


@pytest.fixture
def exported(monkeypatch):
    _reset_globals()
    monkeypatch.setenv(telemetry.ENDPOINT_ENV, "http://otel-collector:4318")
    monkeypatch.setattr(telemetry, "OTLPSpanExporter", RecordingSpanExporter)
    monkeypatch.setattr(telemetry, "OTLPMetricExporter", RecordingMetricExporter)
    monkeypatch.setattr(telemetry, "OTLPLogExporter", RecordingLogExporter)
    handlers = list(logging.getLogger().handlers)
    yield
    telemetry.shut_down()
    logging.getLogger().handlers[:] = handlers
    _reset_globals()


def test_traces_metrics_and_logs_reach_the_collector(exported, monkeypatch):
    monkeypatch.setenv("OTEL_LOGS_ENABLED", "true")
    application = FastAPI()

    @application.get("/ping")
    def ping():
        return {"ok": True}

    @application.get("/health/live")
    def live():
        return {"ok": True}

    assert telemetry.configure_telemetry("unit-service", application) is True
    tracer_provider, meter_provider = trace.get_tracer_provider(), metrics.get_meter_provider()
    assert tracer_provider.resource.attributes["service.name"] == "unit-service"
    # Two copies of a service must not send the same series.
    assert tracer_provider.resource.attributes["service.instance.id"]
    client = TestClient(application)
    assert client.get("/ping").status_code == client.get("/health/live").status_code == 200
    carrier = {"traceparent": "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"}
    telemetry.watch_breaker("unit", lambda: True)
    with telemetry.investigation_span("inv-1", carrier) as span:
        logging.getLogger("unit").warning("inside the investigation")
        telemetry.record_investigation("DONE", 4, 2.0)
    assert f"{span.get_span_context().trace_id:032x}" == "0af7651916cd43dd8448eb211c80319c"
    tracer_provider.force_flush()
    meter_provider.force_flush()
    spans = [item.name for item in RecordingSpanExporter.instances[-1].get_finished_spans()]
    points = {
        metric.name: list(metric.data.data_points)
        for batch in RecordingMetricExporter.instances[-1].batches
        for resource_metrics in batch.resource_metrics
        for scope_metrics in resource_metrics.scope_metrics
        for metric in scope_metrics.metrics
    }
    telemetry.shut_down()

    assert "investigation" in spans and any(name.startswith("GET /ping") for name in spans)
    assert not any("/health" in name for name in spans)
    finished = {p.attributes["status"]: p.value for p in points["commerce_investigations_total"]}
    assert finished == {"DONE": 1, "INSUFFICIENT": 0, "FAILED": 0}  # Zero counts for the alert.
    assert points["commerce_investigation_seconds"][0].sum == 2.0
    assert points["commerce_model_failovers_total"][0].value == 0  # Starts at zero for the alert.
    breakers = {p.attributes["route"]: p.value for p in points["commerce_model_breaker_open"]}
    assert breakers["unit"] == 1
    lines = dict(RecordingLogExporter.instances[-1].lines)
    assert lines["inside the investigation"] == span.get_span_context().trace_id


def test_logs_stay_on_the_console_unless_asked(exported, monkeypatch):
    monkeypatch.delenv("OTEL_LOGS_ENABLED", raising=False)
    before = len(RecordingLogExporter.instances)
    assert telemetry.configure_telemetry("unit-worker") is True
    assert len(RecordingLogExporter.instances) == before


def test_a_failed_investigation_marks_its_span(otel):
    spans, _ = otel
    with pytest.raises(TimeoutError), telemetry.investigation_span("inv-2", {}):
        raise TimeoutError("slow")
    (span,) = spans.get_finished_spans()
    assert span.status.status_code == trace.StatusCode.ERROR
    assert span.attributes["investigation.id"] == "inv-2"
