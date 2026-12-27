# Author: Animesh Kumar Dubey
"""OpenTelemetry traces, metrics and logs, exported over OTLP/HTTP only when configured.

Instruments are created through the global OpenTelemetry API, so they are no-ops until
``configure_telemetry`` installs SDK providers (which it does only when
``OTEL_EXPORTER_OTLP_ENDPOINT`` is set). Logs go to the console always, and to the collector as
well when ``OTEL_LOGS_ENABLED`` is ``true``; each line then carries the trace it belongs to.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager

from fastapi import FastAPI
from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.http.log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.logging.handler import LoggingHandler
from opentelemetry.metrics import CallbackOptions, Observation
from opentelemetry.propagate import extract
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import SERVICE_NAME, Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

INSTRUMENTATION_NAME = "commerce.agents"
ENDPOINT_ENV = "OTEL_EXPORTER_OTLP_ENDPOINT"

_meter = metrics.get_meter(INSTRUMENTATION_NAME)
_providers: list[TracerProvider | MeterProvider | LoggerProvider] = []
_breakers: dict[str, Callable[[], bool]] = {}

investigations_total = _meter.create_counter(
    "commerce_investigations_total", description="Finished investigations by result."
)
investigation_seconds = _meter.create_histogram(
    "commerce_investigation_seconds",
    description="Time from picking up an investigation to its result.",
    explicit_bucket_boundaries_advisory=[1, 2, 5, 10, 20, 40, 60, 120, 300, 600],
)
investigation_model_calls = _meter.create_histogram(
    "commerce_investigation_model_calls",
    description="Model calls of one finished investigation.",
    explicit_bucket_boundaries_advisory=[2, 4, 6, 8, 12, 16, 20, 24],
)
model_calls_total = _meter.create_counter(
    "commerce_model_calls_total", description="Model calls by route and result."
)
model_failovers_total = _meter.create_counter(
    "commerce_model_failovers_total", description="Calls the second model took over."
)
model_tokens_total = _meter.create_counter(
    "commerce_model_tokens_total", description="Model tokens used, prompts and answers together."
)


def _breaker_states(_: CallbackOptions) -> Iterator[Observation]:
    for route, is_open in _breakers.items():
        yield Observation(int(is_open()), {"route": route})


_meter.create_observable_gauge(
    "commerce_model_breaker_open",
    callbacks=[_breaker_states],
    description="1 while calls to a model are paused after failures.",
)


def watch_breaker(route: str, is_open: Callable[[], bool]) -> None:
    _breakers[route] = is_open


def configure_telemetry(service_name: str, app: FastAPI | None = None) -> bool:
    """Send traces, metrics and logs to the collector; only log to the console without one."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    # One line per outgoing HTTP call would bury everything else.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if not os.getenv(ENDPOINT_ENV, "").strip():
        return False
    resource = Resource.create({SERVICE_NAME: service_name})
    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(tracer_provider)
    meter_provider = MeterProvider(
        resource=resource,
        metric_readers=[
            PeriodicExportingMetricReader(OTLPMetricExporter(), export_interval_millis=15_000)
        ],
    )
    metrics.set_meter_provider(meter_provider)
    _providers.extend([tracer_provider, meter_provider])
    # A counter that starts at its first event looks unchanged to an alert, so start it at zero.
    model_failovers_total.add(0)
    for status in ("DONE", "INSUFFICIENT", "FAILED"):
        investigations_total.add(0, {"status": status})
    if os.getenv("OTEL_LOGS_ENABLED", "").strip().lower() == "true":
        logger_provider = LoggerProvider(resource=resource)
        logger_provider.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter()))
        logging.getLogger().addHandler(LoggingHandler(logger_provider=logger_provider))
        _providers.append(logger_provider)
    if app is not None:
        FastAPIInstrumentor.instrument_app(
            app,
            tracer_provider=tracer_provider,
            meter_provider=meter_provider,
            excluded_urls="health",
        )
    return True


def shut_down() -> None:
    """Send what is still waiting before the process ends."""
    while _providers:
        _providers.pop().shutdown()


@contextmanager
def investigation_span(investigation_id: str, carrier: Mapping[str, str]) -> Iterator[trace.Span]:
    """Span around one investigation, joined to the trace of the request that asked for it."""
    with trace.get_tracer(INSTRUMENTATION_NAME).start_as_current_span(
        "investigation",
        context=extract(carrier),
        kind=trace.SpanKind.CONSUMER,
        attributes={"investigation.id": investigation_id},
    ) as span:
        yield span


def record_investigation(status: str, model_calls: int, seconds: float) -> None:
    labels = {"status": status}
    investigations_total.add(1, labels)
    investigation_model_calls.record(model_calls, labels)
    investigation_seconds.record(seconds, labels)
