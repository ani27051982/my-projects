# Author: Animesh Kumar Dubey
"""Central JSON logs: the record format, correlation-id propagation from X-Correlation-Id, trace ids, OTLP."""

from __future__ import annotations

import io
import json
import logging
import sys
import types

import pytest
from fastapi.testclient import TestClient

from crewops.common import logs
from crewops.common.telemetry import Metrics
from crewops.common.web import base_app

TRACE = "4bf92f3577b34da6a3ce929d0e0e4736"
SPAN = "00f067aa0ba902b7"


@pytest.fixture
def captured():
    """configure_logging into a buffer; the root logger is put back afterwards."""
    root = logging.getLogger()
    before = list(root.handlers), root.level
    buffer = io.StringIO()
    logs.configure_logging("test-service", "DEBUG", "json", stream=buffer)
    yield buffer
    root.handlers[:] = before[0]
    root.setLevel(before[1])
    logging.captureWarnings(False)


def lines(buffer: io.StringIO) -> list[dict]:
    return [json.loads(line) for line in buffer.getvalue().splitlines() if line.strip()]


def test_one_json_object_per_line_with_the_standard_fields(captured):
    log = logging.getLogger("crewops.test")
    log.info("snapshot %s written", "snap-1", extra={"run_id": "snap-1", "legs": 12})
    try:
        raise ValueError("boom")
    except ValueError:
        log.exception("cycle failed")
    first, second = lines(captured)
    assert set(first) >= {"ts", "level", "service", "logger", "message"}
    assert first["service"] == "test-service" and first["level"] == "INFO" and first["logger"] == "crewops.test"
    assert first["message"] == "snapshot snap-1 written" and first["run_id"] == "snap-1" and first["legs"] == 12
    assert first["ts"].endswith("+00:00") and "correlation_id" not in first and "trace_id" not in first
    assert second["level"] == "ERROR" and "ValueError: boom" in second["exception"]
    logging.getLogger("x").info("stack", stack_info=True)
    assert "stack" in lines(captured)[-1]


def test_correlation_block_and_extra_override(captured):
    log = logging.getLogger("crewops.test")
    with logs.correlation("bus-event-1") as cid:
        assert cid == "bus-event-1" and logs.correlation_id() == "bus-event-1"
        log.warning("inside")
    log.warning("outside")
    log.warning("explicit", extra={"correlation_id": "given"})
    inside, outside, explicit = lines(captured)
    assert inside["correlation_id"] == "bus-event-1" and "correlation_id" not in outside
    assert explicit["correlation_id"] == "given"
    token = logs.set_correlation_id("manual")
    assert logs.correlation_id() == "manual"
    logs.reset_correlation_id(token)
    assert logs.correlation_id() is None


def test_accept_and_parse_helpers():
    assert logs.accept_correlation_id("abc-123:x.y_z") == "abc-123:x.y_z"
    assert len(logs.accept_correlation_id(None)) == 32
    assert logs.accept_correlation_id("bad id with spaces") != "bad id with spaces"
    assert len(logs.accept_correlation_id("x" * 200)) == 32
    assert logs.parse_traceparent(f"00-{TRACE}-{SPAN}-01") == (TRACE, SPAN)
    assert logs.parse_traceparent(None) is None and logs.parse_traceparent("nonsense") is None
    assert logs.parse_traceparent(f"00-{'0' * 32}-{SPAN}-01") is None


def test_correlation_id_flows_from_the_header_into_logs_and_back(captured):
    app = base_app("svc", Metrics("svc"))
    log = logging.getLogger("crewops.endpoint")

    @app.get("/work")
    def work() -> dict:  # a sync endpoint runs in a worker thread: the context must follow it
        log.info("working")
        return {"cid": logs.correlation_id()}

    @app.get("/async-work")
    async def async_work() -> dict:
        log.info("working async")
        return {"cid": logs.correlation_id()}

    client = TestClient(app)
    given = client.get("/work", headers={"X-Correlation-Id": "req-42"})
    assert given.headers["x-correlation-id"] == "req-42" and given.json()["cid"] == "req-42"
    made = client.get("/async-work")
    new_id = made.headers["x-correlation-id"]
    assert len(new_id) == 32 and made.json()["cid"] == new_id
    rejected = client.get("/work", headers={"X-Correlation-Id": "<script>"})
    assert rejected.headers["x-correlation-id"] != "<script>"
    records = [r for r in lines(captured) if r["logger"] == "crewops.endpoint"]
    assert [r["correlation_id"] for r in records[:2]] == ["req-42", new_id]
    assert logs.correlation_id() is None  # nothing leaks out of the request


def test_traceparent_gives_trace_and_span_ids_without_an_sdk(captured):
    app = base_app("svc", Metrics("svc"))

    @app.get("/traced")
    def traced() -> dict:
        logging.getLogger("crewops.endpoint").info("traced")
        return dict(zip(("trace_id", "span_id"), logs.current_trace(), strict=True))

    out = TestClient(app).get("/traced", headers={"traceparent": f"00-{TRACE}-{SPAN}-01"}).json()
    assert out["trace_id"] == TRACE
    record = [r for r in lines(captured) if r["message"] == "traced"][0]
    assert record["trace_id"] == TRACE and len(record["span_id"]) == 16


def test_traceparent_fallback_when_no_span_is_active():
    token = logs._trace_header.set((TRACE, SPAN))
    try:
        assert logs.current_trace() == (TRACE, SPAN)
    finally:
        logs._trace_header.reset(token)
    assert logs.current_trace() == (None, None)


def test_real_sdk_span_ids_reach_the_log_line(captured):
    from opentelemetry.sdk.trace import TracerProvider

    tracer = TracerProvider().get_tracer("t")
    with tracer.start_as_current_span("work") as span:
        logging.getLogger("crewops.test").info("in span")
        ctx = span.get_span_context()
    record = lines(captured)[-1]
    assert record["trace_id"] == format(ctx.trace_id, "032x") and record["span_id"] == format(ctx.span_id, "016x")


def test_configure_logging_replaces_its_own_handler_and_routes_uvicorn(monkeypatch):
    root = logging.getLogger()
    before = list(root.handlers), root.level
    foreign = logging.NullHandler()
    root.addHandler(foreign)
    try:
        logging.getLogger("uvicorn.access").addHandler(logging.NullHandler())
        monkeypatch.setenv("LOG_LEVEL", "warning")
        monkeypatch.setenv("LOG_FORMAT", "text")
        first = logs.configure_logging("a", stream=io.StringIO())
        buffer = io.StringIO()
        second = logs.configure_logging("b", stream=buffer)
        assert first not in root.handlers and second in root.handlers and foreign in root.handlers
        assert root.level == logging.WARNING and isinstance(second.formatter, logs.TextFormatter)
        assert logging.getLogger("uvicorn.access").handlers == [] and logging.getLogger("uvicorn.access").propagate
        with logs.correlation("cid-1"):
            logging.getLogger("uvicorn.error").warning("text line")
        logging.getLogger("uvicorn.error").warning("no cid")
        out = buffer.getvalue().splitlines()
        assert out[0].endswith("[cid=cid-1]") and "uvicorn.error: text line" in out[0]
        assert "[cid=" not in out[1]
        logs.configure_logging("c", logging.INFO, "json", stream=io.StringIO())
        assert root.level == logging.INFO
    finally:
        root.handlers[:] = before[0]
        root.setLevel(before[1])
        logging.captureWarnings(False)


def test_python_warnings_become_json_lines(captured):
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("always")
        logging.captureWarnings(True)  # catch_warnings restored showwarning; capture again inside the block
        warnings.warn("torch says hi", FutureWarning, stacklevel=1)
    record = [r for r in lines(captured) if r["logger"] == "py.warnings"][0]
    assert "FutureWarning: torch says hi" in record["message"] and record["level"] == "WARNING"
    logging.getLogger("uvicorn.error").info("x", extra={"color_message": "\x1b[36mx"})
    assert "color_message" not in lines(captured)[-1]


def test_middleware_passes_other_scopes_through():
    seen = []

    async def inner(scope, receive, send):
        seen.append(scope["type"])

    import asyncio

    asyncio.run(logs.RequestContextMiddleware(inner)({"type": "lifespan"}, None, None))
    assert seen == ["lifespan"]


# OTLP ---------------------------------------------------------------------------------------------------------
def test_otlp_is_off_without_an_endpoint_or_exporter(caplog, monkeypatch):
    # The exporter is an extra; behave as if it is missing also where it is installed.
    monkeypatch.setitem(sys.modules, "opentelemetry.exporter.otlp.proto.http.trace_exporter", None)
    assert logs.configure_otlp("svc", env={}) is None
    with caplog.at_level(logging.WARNING, logger="crewops.common.logs"):
        assert logs.configure_otlp("svc", env={"OTEL_EXPORTER_OTLP_ENDPOINT": "http://collector:4318"}) is None
    assert "OTLP export is off" in caplog.text and "crewops[otel]" in caplog.text


@pytest.fixture
def fake_exporters(monkeypatch):
    """Stand-ins for the OTLP exporter modules (the `otel` extra is not installed here)."""
    from opentelemetry.sdk.logs.export import InMemoryLogRecordExporter
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    made: dict[str, object] = {}

    class SpanExporter(InMemorySpanExporter):
        def __init__(self) -> None:
            super().__init__()
            made["spans"] = self

    class LogExporter(InMemoryLogRecordExporter):
        def __init__(self) -> None:
            super().__init__()
            made["logs"] = self

    for flavour in ("http", "grpc"):
        base = f"opentelemetry.exporter.otlp.proto.{flavour}"
        trace_mod, log_mod = types.ModuleType(f"{base}.trace_exporter"), types.ModuleType(f"{base}._log_exporter")
        trace_mod.OTLPSpanExporter, log_mod.OTLPLogExporter = SpanExporter, LogExporter
        monkeypatch.setitem(sys.modules, trace_mod.__name__, trace_mod)
        monkeypatch.setitem(sys.modules, log_mod.__name__, log_mod)
    return made


@pytest.mark.parametrize("protocol", ["http/protobuf", "grpc"])
def test_otlp_exports_logs_with_correlation_and_spans(fake_exporters, protocol):
    env = {"OTEL_EXPORTER_OTLP_ENDPOINT": "http://collector:4318", "OTEL_EXPORTER_OTLP_PROTOCOL": protocol}
    setup = logs.configure_otlp("graph-builder", env=env, set_global=False)
    assert setup is not None and setup.handler in logging.getLogger().handlers
    try:
        root = logging.getLogger()
        level = root.level
        root.setLevel(logging.INFO)
        with logs.correlation("otlp-cid"):
            logging.getLogger("crewops.otlp").warning("exported %d", 1)
        root.setLevel(level)
        tracer = setup.tracer_provider.get_tracer("t")
        with tracer.start_as_current_span("unit"):
            pass
        setup.logger_provider.force_flush()
        setup.tracer_provider.force_flush()
        records = [r for r in fake_exporters["logs"].get_finished_logs() if r.log_record.body == "exported 1"]
        assert records, "the warning went out over OTLP"
        record = records[0]
        assert record.log_record.attributes["correlation_id"] == "otlp-cid"
        assert record.log_record.severity_text == "WARNING"
        assert record.resource.attributes["service.name"] == "graph-builder"
        assert [s.name for s in fake_exporters["spans"].get_finished_spans()] == ["unit"]
    finally:
        setup.shutdown()
    assert setup.handler not in logging.getLogger().handlers


def test_otlp_handler_never_raises(monkeypatch):
    class Broken:
        def get_logger(self, name):
            raise RuntimeError("collector gone")

    handler = logs.OtlpLogHandler(Broken(), "svc")
    errors = []
    monkeypatch.setattr(handler, "handleError", errors.append)
    handler.emit(logging.LogRecord("x", logging.ERROR, __file__, 1, "msg", None, None))
    assert len(errors) == 1


def test_without_the_otel_api_the_incoming_traceparent_is_used(monkeypatch):
    monkeypatch.setattr(logs, "_otel_trace", lambda: None)
    assert logs.current_trace() == (None, None)
    token = logs._trace_header.set((TRACE, SPAN))
    try:
        assert logs.current_trace() == (TRACE, SPAN)
    finally:
        logs._trace_header.reset(token)
