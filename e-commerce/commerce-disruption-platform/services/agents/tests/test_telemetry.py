# Author: Animesh Kumar Dubey
"""OpenTelemetry wiring: disabled by default, spans and metrics when providers exist."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry import metrics, trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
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

import app.main as main
import app.telemetry as telemetry
from app.domain import DisruptionAnalysis
from tests.test_api import disruption_payload

HEADERS = {"X-Service-Token": "unit-token"}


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


def metric_points(reader: InMemoryMetricReader) -> dict[str, list]:
    points: dict[str, list] = {}
    data = reader.get_metrics_data()
    for resource_metrics in data.resource_metrics:
        for scope_metrics in resource_metrics.scope_metrics:
            for metric in scope_metrics.metrics:
                points.setdefault(metric.name, []).extend(metric.data.data_points)
    return points


def fake_analysis(body, run_id, status="recommendations_ready", calls=7):
    return DisruptionAnalysis(
        event_id=body.event_id,
        workflow_run_id=run_id,
        status=status,
        risk_band="high",
        findings=[],
        evidence=[],
        recommendations=[],
        model_calls=calls,
    )


def test_configure_is_disabled_without_an_endpoint(monkeypatch):
    monkeypatch.delenv(telemetry.ENDPOINT_ENV, raising=False)
    application = FastAPI()
    assert telemetry.configure_telemetry(application) is False
    assert not getattr(application, "_is_instrumented_by_opentelemetry", False)
    monkeypatch.setenv(telemetry.ENDPOINT_ENV, "   ")
    assert telemetry.configure_telemetry(application) is False
    assert main.TELEMETRY_ENABLED is False


def test_helpers_are_no_ops_without_configured_providers():
    _reset_globals()
    with telemetry.analysis_span("run-noop") as span:
        telemetry.record_analysis(span, "insufficient_evidence", 3)
    assert not span.is_recording()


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


def test_configure_installs_otlp_pipelines_and_instruments_fastapi(monkeypatch):
    _reset_globals()
    monkeypatch.setenv(telemetry.ENDPOINT_ENV, "http://otel-collector:4318")
    monkeypatch.setattr(telemetry, "OTLPSpanExporter", RecordingSpanExporter)
    monkeypatch.setattr(telemetry, "OTLPMetricExporter", RecordingMetricExporter)
    application = FastAPI()

    @application.get("/ping")
    def ping():
        return {"ok": True}

    try:
        assert telemetry.configure_telemetry(application, service_name="unit-service") is True
        assert application._is_instrumented_by_opentelemetry is True
        tracer_provider = trace.get_tracer_provider()
        meter_provider = metrics.get_meter_provider()
        assert isinstance(tracer_provider, TracerProvider)
        assert isinstance(meter_provider, MeterProvider)
        assert tracer_provider.resource.attributes["service.name"] == "unit-service"

        assert TestClient(application).get("/ping").json() == {"ok": True}
        with telemetry.analysis_span("run-otlp") as span:
            telemetry.record_analysis(span, "recommendations_ready", 4)
        tracer_provider.force_flush()
        meter_provider.force_flush()

        names = {item.name for item in RecordingSpanExporter.instances[-1].get_finished_spans()}
        assert "agent.analysis" in names
        assert any(name.startswith("GET /ping") for name in names)
        exported = {
            metric.name
            for batch in RecordingMetricExporter.instances[-1].batches
            for resource_metrics in batch.resource_metrics
            for scope_metrics in resource_metrics.scope_metrics
            for metric in scope_metrics.metrics
        }
        assert {"commerce_analyses_total", "commerce_analysis_model_calls"} <= exported
    finally:
        FastAPIInstrumentor.uninstrument_app(application)
        trace.get_tracer_provider().shutdown()
        metrics.get_meter_provider().shutdown()
        _reset_globals()


def test_analysis_span_and_metrics_are_recorded_for_successful_analyses(otel, monkeypatch):
    spans, reader = otel
    monkeypatch.setenv("SERVICE_TOKEN", "unit-token")
    monkeypatch.setattr(
        main, "analyze_disruption", lambda graph, body, run_id: fake_analysis(body, run_id)
    )
    main.app.state.graph = object()
    try:
        client = TestClient(main.app)
        for _ in range(2):
            response = client.post(
                "/internal/v1/disruptions/analyze", headers=HEADERS, json=disruption_payload()
            )
            assert response.status_code == 200
    finally:
        del main.app.state.graph

    finished = [span for span in spans.get_finished_spans() if span.name == "agent.analysis"]
    assert len(finished) == 2
    run_ids = [span.attributes["workflow_run_id"] for span in finished]
    assert run_ids[-1] == response.json()["workflow_run_id"]
    assert len(set(run_ids)) == 2
    attributes = finished[0].attributes
    assert attributes["model_calls"] == 7
    assert attributes["status"] == "recommendations_ready"

    points = metric_points(reader)
    (counter,) = points["commerce_analyses_total"]
    assert counter.value == 2
    assert dict(counter.attributes) == {"status": "recommendations_ready"}
    (histogram,) = points["commerce_analysis_model_calls"]
    assert (histogram.count, histogram.sum) == (2, 14)


def test_failed_analysis_is_marked_on_the_span_and_not_counted(otel, monkeypatch):
    spans, reader = otel
    monkeypatch.setenv("SERVICE_TOKEN", "unit-token")
    monkeypatch.setattr(
        main, "analyze_disruption", lambda *args: (_ for _ in ()).throw(TimeoutError("slow"))
    )
    main.app.state.graph = object()
    try:
        response = TestClient(main.app).post(
            "/internal/v1/disruptions/analyze", headers=HEADERS, json=disruption_payload()
        )
    finally:
        del main.app.state.graph
    assert response.status_code == 503
    (span,) = [span for span in spans.get_finished_spans() if span.name == "agent.analysis"]
    assert span.status.status_code == trace.StatusCode.ERROR
    assert "status" not in span.attributes
    assert "commerce_analyses_total" not in metric_points(reader)
