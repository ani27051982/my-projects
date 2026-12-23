"""Traces and logs for the OpenTelemetry collector. Author: Animesh Kumar Dubey.

Nothing is sent until ``configure`` runs with ``OTEL_EXPORTER_OTLP_ENDPOINT`` set. Metrics are not
part of this: Prometheus reads them from ``/metrics``. Lines and spans hold ids, never measurements.
"""

import logging
import os
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager

from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.logging.handler import LoggingHandler
from opentelemetry.propagate import extract, inject
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.resources import SERVICE_NAME, Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

NAME = "exam-ai-risk"
ENDPOINT = "OTEL_EXPORTER_OTLP_ENDPOINT"
Headers = Iterable[tuple[str, bytes]]
_providers: list[TracerProvider | LoggerProvider] = []


def configure(app: FastAPI, env: Mapping[str, str] = os.environ) -> None:
    """Send traces and logs to the collector. Without an address they stay in this process."""
    if not env.get(ENDPOINT):
        return
    resource = Resource.create({SERVICE_NAME: NAME})
    tracers = TracerProvider(resource=resource)
    tracers.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(tracers)
    loggers = LoggerProvider(resource=resource)
    loggers.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter()))
    logging.getLogger().addHandler(LoggingHandler(logger_provider=loggers))
    _providers.extend([tracers, loggers])
    FastAPIInstrumentor.instrument_app(app, tracer_provider=tracers, excluded_urls="health,metrics")


def shut_down() -> None:
    """Send what is still waiting before the process ends."""
    while _providers:
        _providers.pop().shutdown()


@contextmanager
def message_span(topic: str, headers: Headers) -> Iterator[None]:
    """A span around one Kafka message, joined to the trace of the request that caused it."""
    carrier = {name: value.decode("ascii", errors="replace") for name, value in headers}
    with trace.get_tracer(NAME).start_as_current_span(
        f"{topic} process", context=extract(carrier), kind=trace.SpanKind.CONSUMER
    ):
        yield


def outgoing_headers() -> list[tuple[str, bytes]]:
    """The current trace as Kafka headers, so that the next service goes on with it."""
    carrier: dict[str, str] = {}
    inject(carrier)
    return [(name, value.encode()) for name, value in carrier.items()]
