# Author: Animesh Kumar Dubey
"""Central logging for every Python service: one JSON object per line on stdout, configured in one place.

Each record carries `ts`, `level`, `service`, `logger`, `message`, and, when known, `trace_id`, `span_id` and
`correlation_id`. The correlation id comes from the incoming `X-Correlation-Id` header (a new one is made when
it is missing or malformed) and is echoed on the response; trace and span ids come from the current
OpenTelemetry span, or from the W3C `traceparent` header when the OpenTelemetry API is not installed.

OTLP export of traces and logs to the OpenTelemetry Collector is optional: `configure_otlp` turns it on only
when OTEL_EXPORTER_OTLP_ENDPOINT is set and the OpenTelemetry SDK and OTLP exporter can be imported (the `otel`
extra). Without them every function here still works and nothing is exported.

    LOG_LEVEL=INFO  LOG_FORMAT=json|text  OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318
"""
from __future__ import annotations

import contextlib
import importlib
import json
import logging
import os
import re
import sys
import uuid
from collections.abc import Iterator, Mapping
from contextvars import ContextVar, Token
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, TextIO

CORRELATION_HEADER = "X-Correlation-Id"
_VALID_ID = re.compile(r"^[A-Za-z0-9._:\-]{1,128}$")
_TRACEPARENT = re.compile(r"^[0-9a-f]{2}-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}$")
_correlation: ContextVar[str | None] = ContextVar("crewops_correlation_id", default=None)
_trace_header: ContextVar[tuple[str, str] | None] = ContextVar("crewops_traceparent", default=None)
_service = {"name": "crewops"}

# Attributes every LogRecord has; anything else on a record came from `extra=` and is logged too.
_STANDARD = set(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {"message", "asctime", "taskName",
                                                                          "color_message"}
_HANDLER_MARK = "_crewops_handler"


# Correlation and trace ids ------------------------------------------------------------------------------------
def correlation_id() -> str | None:
    return _correlation.get()


def set_correlation_id(value: str | None) -> Token[str | None]:
    return _correlation.set(value)


def reset_correlation_id(token: Token[str | None]) -> None:
    _correlation.reset(token)


def accept_correlation_id(value: str | None) -> str:
    """The caller's id when it is a safe token (letters, digits, . _ : -, at most 128), else a new one."""
    if value and _VALID_ID.match(value.strip()):
        return value.strip()
    return uuid.uuid4().hex


@contextlib.contextmanager
def correlation(value: str | None = None) -> Iterator[str]:
    """Bind a correlation id for the block (a bus handler, a background cycle)."""
    cid = accept_correlation_id(value)
    token = _correlation.set(cid)
    try:
        yield cid
    finally:
        _correlation.reset(token)


def parse_traceparent(value: str | None) -> tuple[str, str] | None:
    """(trace_id, span_id) from a W3C traceparent header, or None."""
    if not value:
        return None
    found = _TRACEPARENT.match(value.strip().lower())
    if found is None or set(found.group(1)) == {"0"} or set(found.group(2)) == {"0"}:
        return None
    return found.group(1), found.group(2)


def _otel_trace() -> Any:
    try:
        from opentelemetry import trace
    except ImportError:  # pragma: no cover - the API is installed in the dev environment
        return None
    return trace


def current_trace() -> tuple[str | None, str | None]:
    """Hex trace and span id of the current span, else of the incoming traceparent, else (None, None)."""
    trace = _otel_trace()
    if trace is not None:
        ctx = trace.get_current_span().get_span_context()
        if ctx.is_valid:
            return format(ctx.trace_id, "032x"), format(ctx.span_id, "016x")
    header = _trace_header.get()
    return header if header is not None else (None, None)


# Formatting ---------------------------------------------------------------------------------------------------
class JsonFormatter(logging.Formatter):
    """One JSON object per record; `extra=` fields are kept at the top level when they do not clash."""

    def __init__(self, service: str | None = None) -> None:
        super().__init__()
        self.service = service

    def format(self, record: logging.LogRecord) -> str:
        doc: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "service": self.service or _service["name"],
            "logger": record.name,
            "message": record.getMessage(),
        }
        trace_id, span_id = current_trace()
        if trace_id:
            doc["trace_id"], doc["span_id"] = trace_id, span_id
        cid = getattr(record, "correlation_id", None) or correlation_id()
        if cid:
            doc["correlation_id"] = cid
        for key, value in vars(record).items():
            if key not in _STANDARD and key not in doc and not key.startswith("_"):
                doc[key] = value
        if record.exc_info:
            doc["exception"] = self.formatException(record.exc_info)
        if record.stack_info:
            doc["stack"] = self.formatStack(record.stack_info)
        return json.dumps(doc, default=str, ensure_ascii=False)


class TextFormatter(logging.Formatter):
    """For a person at a terminal (LOG_FORMAT=text); the same fields, one readable line."""

    def __init__(self, service: str | None = None) -> None:
        super().__init__("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
        self.service = service

    def format(self, record: logging.LogRecord) -> str:
        line = super().format(record)
        cid = correlation_id()
        return f"{line} [cid={cid}]" if cid else line


def configure_logging(service: str, level: str | int | None = None, fmt: str | None = None,
                      stream: TextIO | None = None) -> logging.Handler:
    """Send every logger (uvicorn's and Python warnings included) through one handler on the root logger. Safe to
    call again: the handler from an earlier call is replaced, handlers added by others (pytest) are left alone."""
    _service["name"] = service
    level = level if level is not None else os.environ.get("LOG_LEVEL", "INFO")
    fmt = (fmt or os.environ.get("LOG_FORMAT", "json")).lower()
    root = logging.getLogger()
    for old in [h for h in root.handlers if getattr(h, _HANDLER_MARK, False)]:
        root.removeHandler(old)
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(TextFormatter(service) if fmt == "text" else JsonFormatter(service))
    setattr(handler, _HANDLER_MARK, True)
    root.addHandler(handler)
    root.setLevel(level.upper() if isinstance(level, str) else level)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        named = logging.getLogger(name)
        named.handlers.clear()
        named.propagate = True
    logging.captureWarnings(True)  # Python warnings become log records too, so stdout stays one JSON per line
    return handler


# HTTP middleware ----------------------------------------------------------------------------------------------
class RequestContextMiddleware:
    """Pure ASGI middleware: binds the correlation id (and the traceparent ids) for the request, opens an
    OpenTelemetry server span when the API is installed (a no-op without the SDK), echoes X-Correlation-Id."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        cid = accept_correlation_id(headers.get(CORRELATION_HEADER.lower()))
        c_token = _correlation.set(cid)
        t_token = _trace_header.set(parse_traceparent(headers.get("traceparent")))
        status: dict[str, int] = {}

        async def send_with_id(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                message.setdefault("headers", [])
                message["headers"] = [*message["headers"], (b"x-correlation-id", cid.encode())]
            await send(message)

        try:
            with _server_span(scope, headers, cid, status):
                await self.app(scope, receive, send_with_id)
        finally:
            _trace_header.reset(t_token)
            _correlation.reset(c_token)


@contextlib.contextmanager
def _server_span(scope: dict[str, Any], headers: Mapping[str, str], cid: str,
                 status: dict[str, int]) -> Iterator[None]:
    trace = _otel_trace()
    if trace is None:  # pragma: no cover - the API is installed in the dev environment
        yield
        return
    from opentelemetry import context, propagate

    parent = propagate.extract(dict(headers))
    token = context.attach(parent)
    try:
        tracer = trace.get_tracer("crewops.http")
        method = scope.get("method", "GET")
        with tracer.start_as_current_span(f"{method} {scope.get('path', '')}", kind=trace.SpanKind.SERVER,
                                          attributes={"http.request.method": method,
                                                      "url.path": scope.get("path", ""),
                                                      "crewops.correlation_id": cid}) as span:
            yield
            if "code" in status:
                span.set_attribute("http.response.status_code", status["code"])
    finally:
        context.detach(token)


# OTLP export --------------------------------------------------------------------------------------------------
_SEVERITY = {logging.DEBUG: 5, logging.INFO: 9, logging.WARNING: 13, logging.ERROR: 17, logging.CRITICAL: 21}


class OtlpLogHandler(logging.Handler):
    """Hands each record to an OpenTelemetry LoggerProvider; trace context is taken from the current span."""

    def __init__(self, provider: Any, service: str) -> None:
        super().__init__()
        self.provider = provider
        self.service = service
        setattr(self, _HANDLER_MARK + "_otlp", True)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            from opentelemetry.logs import SeverityNumber

            attributes: dict[str, Any] = {"service": self.service, "code.function.name": record.funcName,
                                          "code.file.path": record.pathname, "code.line.number": record.lineno}
            cid = correlation_id()
            if cid:
                attributes["correlation_id"] = cid
            self.provider.get_logger(record.name).emit(
                timestamp=int(record.created * 1e9), severity_text=record.levelname,
                severity_number=SeverityNumber(_SEVERITY.get(record.levelno, 9)), body=record.getMessage(),
                attributes=attributes)
        except Exception:  # noqa: BLE001 - logging must never raise into the caller
            self.handleError(record)


@dataclass
class OtelSetup:
    tracer_provider: Any
    logger_provider: Any
    handler: OtlpLogHandler

    def shutdown(self) -> None:
        logging.getLogger().removeHandler(self.handler)
        self.logger_provider.shutdown()
        self.tracer_provider.shutdown()


def configure_otlp(service: str, env: Mapping[str, str] | None = None, set_global: bool = True) -> OtelSetup | None:
    """Export traces and logs over OTLP when OTEL_EXPORTER_OTLP_ENDPOINT is set and the SDK and exporter import.

    OTEL_EXPORTER_OTLP_PROTOCOL picks `http/protobuf` (default, port 4318) or `grpc` (port 4317); the exporters
    read the endpoint and headers from the standard OTEL_* variables themselves. Returns None when off."""
    env = os.environ if env is None else env
    log = logging.getLogger(__name__)
    if not env.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        return None
    flavour = "grpc" if env.get("OTEL_EXPORTER_OTLP_PROTOCOL", "http/protobuf") == "grpc" else "http"
    try:
        from opentelemetry import trace
        from opentelemetry.logs import set_logger_provider
        from opentelemetry.sdk.logs import LoggerProvider
        from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        span_exporter = importlib.import_module(f"opentelemetry.exporter.otlp.proto.{flavour}.trace_exporter")
        log_exporter = importlib.import_module(f"opentelemetry.exporter.otlp.proto.{flavour}._log_exporter")
    except ImportError as exc:
        log.warning("OTLP export is off: %s (install the crewops[otel] extra)", exc)
        return None
    from crewops import __version__

    resource = Resource.create({"service.name": service, "service.namespace": "crewops",
                                "service.version": __version__})
    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(BatchSpanProcessor(span_exporter.OTLPSpanExporter()))
    logger_provider = LoggerProvider(resource=resource)
    logger_provider.add_log_record_processor(BatchLogRecordProcessor(log_exporter.OTLPLogExporter()))
    if set_global:  # pragma: no cover - a process-wide switch; tests use set_global=False
        trace.set_tracer_provider(tracer_provider)
        set_logger_provider(logger_provider)
    handler = OtlpLogHandler(logger_provider, service)
    logging.getLogger().addHandler(handler)
    log.info("OTLP export of traces and logs is on (%s)", flavour)
    return OtelSetup(tracer_provider, logger_provider, handler)
