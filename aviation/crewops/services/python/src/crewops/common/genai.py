# Author: Animesh Kumar Dubey
"""OpenTelemetry GenAI semantic conventions for model calls: one CLIENT span per chat call, named
`{gen_ai.operation.name} {gen_ai.request.model}`, with the request, response and token-usage attributes.

The attribute names follow the GenAI conventions as published in OpenTelemetry semantic conventions
GENAI_SEMCONV_VERSION (the release the pinned `opentelemetry-semantic-conventions` package carries). They are
still marked Development upstream, so the version is pinned here, sent as the tracer's schema URL and recorded
on every span as `crewops.genai.semconv_version`; move it on purpose, never by accident.

Prompt and answer text are not recorded (no gen_ai.input.messages / gen_ai.output.messages): NOTAM text and
fact sheets stay out of the trace store. Without the OpenTelemetry API, or without an SDK, every call is a
no-op apart from filling `GenAiCall.attributes`, which the tests read.
"""
from __future__ import annotations

import contextlib
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

GENAI_SEMCONV_VERSION = "1.45.0"
SCHEMA_URL = f"https://opentelemetry.io/schemas/{GENAI_SEMCONV_VERSION}"
VERSION_ATTRIBUTE = "crewops.genai.semconv_version"

# Attribute names (kept as strings so the incubating semconv package is not a runtime dependency)
OPERATION = "gen_ai.operation.name"
PROVIDER = "gen_ai.provider.name"
REQUEST_MODEL = "gen_ai.request.model"
REQUEST_TEMPERATURE = "gen_ai.request.temperature"
REQUEST_MAX_TOKENS = "gen_ai.request.max_tokens"
OUTPUT_TYPE = "gen_ai.output.type"
RESPONSE_MODEL = "gen_ai.response.model"
RESPONSE_ID = "gen_ai.response.id"
FINISH_REASONS = "gen_ai.response.finish_reasons"
INPUT_TOKENS = "gen_ai.usage.input_tokens"
OUTPUT_TOKENS = "gen_ai.usage.output_tokens"
ERROR_TYPE = "error.type"
SERVER_ADDRESS = "server.address"
SERVER_PORT = "server.port"


def request_attributes(operation: str, model: str, provider: str, *, temperature: float | None = None,
                       max_tokens: int | None = None, output_type: str | None = None,
                       server_address: str | None = None, server_port: int | None = None) -> dict[str, Any]:
    """The attributes known before the call; None values are left out, as the conventions ask."""
    attrs: dict[str, Any] = {OPERATION: operation, PROVIDER: provider, REQUEST_MODEL: model,
                             REQUEST_TEMPERATURE: temperature, REQUEST_MAX_TOKENS: max_tokens,
                             OUTPUT_TYPE: output_type, SERVER_ADDRESS: server_address, SERVER_PORT: server_port,
                             VERSION_ATTRIBUTE: GENAI_SEMCONV_VERSION}
    return {k: v for k, v in attrs.items() if v is not None}


@dataclass
class GenAiCall:
    """What one call learned; mirrored onto the span when there is a recording one."""

    name: str
    attributes: dict[str, Any]
    span: Any = None
    attempts: int = 0
    failed: bool = field(default=False)

    def set(self, key: str, value: Any) -> None:
        if value is None:
            return
        self.attributes[key] = value
        if self.span is not None:
            self.span.set_attribute(key, value)

    def response(self, model: str | None = None, response_id: str | None = None,
                 finish_reasons: list[str] | None = None) -> None:
        self.set(RESPONSE_MODEL, model)
        self.set(RESPONSE_ID, response_id)
        reasons = [r for r in (finish_reasons or []) if r]
        if reasons:
            self.set(FINISH_REASONS, reasons)

    def usage(self, input_tokens: int | None, output_tokens: int | None) -> None:
        self.set(INPUT_TOKENS, int(input_tokens) if input_tokens is not None else None)
        self.set(OUTPUT_TOKENS, int(output_tokens) if output_tokens is not None else None)

    def record_usage(self, body: Any) -> None:
        """Read model, id, finish reason and usage from an OpenAI-compatible chat-completions answer."""
        if not isinstance(body, dict):
            return
        choices = body.get("choices") or []
        reason = choices[0].get("finish_reason") if choices and isinstance(choices[0], dict) else None
        self.response(body.get("model"), body.get("id"), [reason] if reason else None)
        usage = body.get("usage") or {}
        if isinstance(usage, dict):
            self.usage(usage.get("prompt_tokens", usage.get("input_tokens")),
                       usage.get("completion_tokens", usage.get("output_tokens")))

    def error(self, exc: BaseException, error_type: str | None = None) -> None:
        self.failed = True
        self.set(ERROR_TYPE, error_type or type(exc).__name__)
        if self.span is not None:
            with contextlib.suppress(Exception):  # an exotic span must not break the fallback path
                from opentelemetry.trace import Status, StatusCode

                self.span.set_status(Status(StatusCode.ERROR, str(exc)[:200]))


def _default_tracer() -> Any:
    try:
        from opentelemetry import trace
    except ImportError:  # pragma: no cover - the API is installed in the dev environment
        return None
    return trace.get_tracer("crewops.genai", schema_url=SCHEMA_URL)


class GenAiTelemetry:
    """Opens GenAI spans. `tracer` is any object with start_as_current_span (an SDK tracer or a fake)."""

    def __init__(self, provider: str = "vllm", tracer: Any = None) -> None:
        self.provider = provider
        self._tracer = tracer
        self.last: GenAiCall | None = None

    @property
    def tracer(self) -> Any:
        return self._tracer if self._tracer is not None else _default_tracer()

    @contextlib.contextmanager
    def chat(self, model: str, **request: Any) -> Iterator[GenAiCall]:
        attrs = request_attributes("chat", model, self.provider, **request)
        call = GenAiCall(f"chat {model}", attrs)
        self.last = call
        tracer = self.tracer
        if tracer is None:  # pragma: no cover - the API is installed in the dev environment
            try:
                yield call
            except BaseException as exc:
                call.error(exc)
                raise
            return
        kind = _client_kind()
        with tracer.start_as_current_span(call.name, kind=kind, attributes=dict(attrs),
                                          record_exception=False, set_status_on_exception=False) as span:
            call.span = span
            try:
                yield call
            except BaseException as exc:
                if not call.failed:
                    call.error(exc)
                raise
            finally:
                if call.attempts:
                    call.set("crewops.llm.attempts", call.attempts)


def _client_kind() -> Any:
    try:
        from opentelemetry.trace import SpanKind
    except ImportError:  # pragma: no cover
        return None
    return SpanKind.CLIENT
