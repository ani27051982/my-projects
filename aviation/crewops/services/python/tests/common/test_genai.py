# Author: Animesh Kumar Dubey
"""OpenTelemetry GenAI semantic conventions on LLM calls: attribute names, the pinned version, error types."""

from __future__ import annotations

import contextlib
import json

import httpx
import pytest

from crewops.common import genai
from crewops.common.resilience import CircuitBreaker
from crewops.notam import prompts
from crewops.notam.llm import LlmClient, LlmError, LlmUnavailable, TransientLlmError
from crewops.notam.schema import llm_json_schema


def answer(content: str = '{"ok": true}', usage: bool = True) -> httpx.Response:
    body = {
        "id": "chatcmpl-7",
        "model": "qwen2.5-7b-instruct",
        "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
    }
    if usage:
        body["usage"] = {"prompt_tokens": 321, "completion_tokens": 45}
    return httpx.Response(200, json=body)


class FakeSpan:
    def __init__(self, name: str, attributes: dict) -> None:
        self.name, self.attributes, self.status = name, dict(attributes), None

    def set_attribute(self, key, value):
        self.attributes[key] = value

    def set_status(self, status):
        self.status = status


class FakeTracer:
    def __init__(self) -> None:
        self.spans: list[FakeSpan] = []
        self.kinds: list = []

    @contextlib.contextmanager
    def start_as_current_span(self, name, kind=None, attributes=None, **_):
        span = FakeSpan(name, attributes or {})
        self.spans.append(span)
        self.kinds.append(kind)
        yield span


def client(handler, tracer=None, **kwargs) -> LlmClient:
    return LlmClient(
        "http://vllm:8000/v1",
        "qwen2.5-7b-instruct",
        transport=httpx.MockTransport(handler),
        sleep=lambda s: None,
        telemetry=genai.GenAiTelemetry("vllm", tracer),
        **kwargs,
    )


def test_request_attributes_drop_unknowns_and_pin_the_version():
    attrs = genai.request_attributes("chat", "m", "vllm", temperature=0, max_tokens=None)
    assert attrs == {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "vllm",
        "gen_ai.request.model": "m",
        "gen_ai.request.temperature": 0,
        genai.VERSION_ATTRIBUTE: genai.GENAI_SEMCONV_VERSION,
    }
    assert genai.SCHEMA_URL.endswith(genai.GENAI_SEMCONV_VERSION)


def test_successful_call_records_request_response_and_usage_on_the_span():
    tracer = FakeTracer()
    llm = client(lambda request: answer(), tracer)
    llm.complete(prompts.notam_messages("A1/26", "notam-v1"), llm_json_schema())
    (span,) = tracer.spans
    assert span.name == "chat qwen2.5-7b-instruct"
    from opentelemetry.trace import SpanKind

    assert tracer.kinds == [SpanKind.CLIENT]
    a = span.attributes
    assert a["gen_ai.operation.name"] == "chat" and a["gen_ai.provider.name"] == "vllm"
    assert a["gen_ai.request.model"] == "qwen2.5-7b-instruct" and a["gen_ai.request.temperature"] == 0
    assert a["gen_ai.request.max_tokens"] == 512 and a["gen_ai.output.type"] == "json"
    assert a["server.address"] == "vllm" and a["server.port"] == 8000
    assert a["gen_ai.response.model"] == "qwen2.5-7b-instruct" and a["gen_ai.response.id"] == "chatcmpl-7"
    assert a["gen_ai.response.finish_reasons"] == ["stop"]
    assert a["gen_ai.usage.input_tokens"] == 321 and a["gen_ai.usage.output_tokens"] == 45
    assert a["crewops.genai.semconv_version"] == genai.GENAI_SEMCONV_VERSION and a["crewops.llm.attempts"] == 1
    assert "error.type" not in a and span.status is None
    assert llm.telemetry.last.attributes == {k: v for k, v in a.items() if k != "crewops.llm.attempts"} | {
        "crewops.llm.attempts": 1
    }


def test_text_output_and_missing_usage_are_left_out():
    llm = client(lambda request: answer("plain briefing", usage=False))
    assert llm.complete([{"role": "user", "content": "hi"}]) == "plain briefing"
    attrs = llm.telemetry.last.attributes
    assert attrs["gen_ai.output.type"] == "text" and "gen_ai.usage.input_tokens" not in attrs


def test_retries_are_counted_and_failures_typed():
    calls = {"n": 0}

    def flaky(request):
        calls["n"] += 1
        return httpx.Response(503) if calls["n"] < 2 else answer()

    tracer = FakeTracer()
    llm = client(flaky, tracer, retries=2)
    llm.complete([{"role": "user", "content": "x"}])
    assert tracer.spans[-1].attributes["crewops.llm.attempts"] == 2

    def slow(request):
        raise httpx.ReadTimeout("slow")

    timed_out = client(slow, tracer, retries=0)
    with pytest.raises(LlmError):
        timed_out.complete([{"role": "user", "content": "x"}])
    assert tracer.spans[-1].attributes["error.type"] == "timeout" and tracer.spans[-1].status is not None

    down = client(lambda r: httpx.Response(502), tracer, retries=0)
    with pytest.raises(LlmError):
        down.complete([{"role": "user", "content": "x"}])
    assert tracer.spans[-1].attributes["error.type"] == "TransientLlmError"

    refused = client(lambda r: httpx.Response(400, text="bad"), tracer, retries=0)
    with pytest.raises(LlmError):
        refused.complete([{"role": "user", "content": "x"}])
    assert tracer.spans[-1].attributes["error.type"] == "LlmError"


def test_open_breaker_and_full_bulkhead_are_typed():
    tracer = FakeTracer()
    breaker = CircuitBreaker("llm", failure_threshold=1, reset_timeout=60, failure_on=(TransientLlmError,))
    llm = client(lambda r: httpx.Response(500), tracer, retries=0, breaker=breaker)
    with pytest.raises(LlmError):
        llm.complete([{"role": "user", "content": "x"}])
    with pytest.raises(LlmUnavailable):
        llm.complete([{"role": "user", "content": "x"}])
    assert tracer.spans[-1].attributes["error.type"] == "circuit_open"
    assert "crewops.llm.attempts" not in tracer.spans[-1].attributes

    from crewops.common.resilience import Bulkhead

    full = Bulkhead("llm", max_concurrent=1)
    full.acquire()
    busy = client(lambda r: answer(), tracer, bulkhead=full)
    with pytest.raises(LlmUnavailable):
        busy.complete([{"role": "user", "content": "x"}])
    assert tracer.spans[-1].attributes["error.type"] == "bulkhead_full"


def test_with_a_real_sdk_tracer_the_span_is_exported_with_the_schema_url():
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    from opentelemetry.trace import StatusCode

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = provider.get_tracer("crewops.genai", schema_url=genai.SCHEMA_URL)
    llm = client(lambda r: answer(json.dumps({"a": 1})), tracer)
    llm.complete([{"role": "user", "content": "x"}], {"type": "object"})
    broken = client(lambda r: httpx.Response(500), tracer, retries=0)
    with pytest.raises(LlmError):
        broken.complete([{"role": "user", "content": "x"}])
    ok, failed = exporter.get_finished_spans()
    assert ok.instrumentation_scope.schema_url == genai.SCHEMA_URL
    assert ok.attributes["gen_ai.usage.output_tokens"] == 45 and ok.status.status_code is StatusCode.UNSET
    assert failed.status.status_code is StatusCode.ERROR and failed.attributes["error.type"] == "TransientLlmError"


def test_default_tracer_is_a_harmless_no_op_without_an_sdk():
    llm = LlmClient("http://vllm/v1", "m", transport=httpx.MockTransport(lambda r: answer()))
    assert llm.complete([{"role": "user", "content": "x"}]) == '{"ok": true}'
    assert llm.telemetry.provider == "vllm" and llm.telemetry.tracer is not None
    assert llm.telemetry.last.attributes["gen_ai.usage.input_tokens"] == 321


def test_record_usage_ignores_odd_bodies():
    call = genai.GenAiCall("chat m", {})
    call.record_usage(["not", "a", "dict"])
    call.record_usage({"choices": ["x"], "usage": "none"})
    call.record_usage({"usage": {"input_tokens": 3, "output_tokens": 4}})
    assert call.attributes == {"gen_ai.usage.input_tokens": 3, "gen_ai.usage.output_tokens": 4}
    call.error(RuntimeError("x"))
    assert call.attributes["error.type"] == "RuntimeError" and call.failed


def test_an_exception_inside_the_block_is_recorded_once():
    tracer = FakeTracer()
    telemetry = genai.GenAiTelemetry("vllm", tracer)
    with pytest.raises(KeyError), telemetry.chat("m") as call:
        raise KeyError("x")
    assert call.attributes["error.type"] == "KeyError" and tracer.spans[0].attributes["error.type"] == "KeyError"
