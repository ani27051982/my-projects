"""Chat backends behind one interface: an OpenAI-compatible HTTP client, a rule-based stand-in, and an
optional local Hugging Face transformers model (Qwen2.5-0.5B-Instruct), loaded only when asked for.

Tested here only with the stand-in, directly and behind a local fake OpenAI-compatible server: no model could
be downloaded on the build machine, so no real language model has been run against this code yet.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import json
import os
import random
import re
import time
from collections.abc import Callable
from typing import Any, Protocol

import httpx

from crewops.common.config import Settings
from crewops.common.genai import GenAiCall, GenAiTelemetry
from crewops.common.resilience import (
    Bulkhead,
    BulkheadFullError,
    CircuitBreaker,
    CircuitOpenError,
    Policy,
    Retry,
    RetryableError,
)
from crewops.common.telemetry import Metrics
from crewops.notam import prompts, standin

Messages = list[dict[str, str]]


class LlmError(RuntimeError):
    """The backend gave no usable answer after its retries."""


class LlmUnavailable(LlmError):
    """No call was made: the circuit breaker is open or the bulkhead is full."""


class TransientLlmError(LlmError, RetryableError):
    """A failure worth another attempt (timeout, transport error, 429, 5xx, malformed answer)."""


class ChatBackend(Protocol):
    model_id: str

    def complete(self, messages: Messages, json_schema: dict[str, Any] | None = None) -> str: ...


def parse_json(content: str) -> dict[str, Any]:
    """The JSON object in a reply; tolerates code fences and text around it."""
    content = content.strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", content, re.S)
    if fenced:
        content = fenced.group(1).strip()
    try:
        value = json.loads(content)
    except json.JSONDecodeError:
        start, end = content.find("{"), content.rfind("}")
        if start < 0 or end <= start:
            raise LlmError("reply holds no JSON object") from None
        try:
            value = json.loads(content[start : end + 1])
        except json.JSONDecodeError as exc:
            raise LlmError(f"reply is not valid JSON: {exc}") from None
    if not isinstance(value, dict):
        raise LlmError("reply JSON is not an object")
    return value


def complete_json(backend: ChatBackend, messages: Messages, json_schema: dict[str, Any], attempts: int = 2) -> dict:
    """Ask for JSON and parse it; a reply that is not JSON is asked for again, up to `attempts` times."""
    last: LlmError | None = None
    for _ in range(max(attempts, 1)):
        try:
            return parse_json(backend.complete(messages, json_schema))
        except LlmError as exc:
            last = exc
    assert last is not None
    raise last


class LlmClient:
    """Any OpenAI-compatible chat-completions server (vLLM, llama.cpp server, Ollama, TGI, ...).

    JSON-only output is requested with response_format json_schema. Every call is guarded:
    retry (timeouts, transport errors, 429, 5xx and malformed answers, exponential back-off with full
    jitter), then a circuit breaker (counts those same failures), then a bulkhead (caps calls in flight).
    Other 4xx answers fail at once and do not trip the breaker. An open breaker or a full bulkhead raises
    LlmUnavailable, a kind of LlmError, so callers fall back exactly as when the model gives no answer.

    Each call is one OpenTelemetry GenAI span (`chat {model}`) with the request, response and token-usage
    attributes of the pinned GenAI semantic conventions (crewops.common.genai); a no-op without an SDK.
    """

    def __init__(
        self,
        base_url: str,
        model: str,
        timeout: float = 20.0,
        retries: int = 2,
        api_key: str | None = None,
        transport: httpx.BaseTransport | None = None,
        backoff: float = 0.5,
        sleep: Callable[[float], None] = time.sleep,
        jitter: str = "full",
        breaker: CircuitBreaker | None = None,
        bulkhead: Bulkhead | None = None,
        metrics: Metrics | None = None,
        rng: random.Random | None = None,
        telemetry: GenAiTelemetry | None = None,
        provider: str = "vllm",
    ) -> None:
        if not base_url:
            raise ValueError("LlmClient needs a base URL such as http://vllm:8000/v1")
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.http = httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout, headers=headers, transport=transport)
        self.model_id = model
        self.retries = retries
        self.backoff = backoff
        self.sleep = sleep
        self.retry = Retry(
            max_attempts=retries + 1,
            base_delay=backoff,
            jitter=jitter,
            retry_on=(TransientLlmError,),
            name="llm",
            metrics=metrics,
            sleep=sleep,
            rng=rng or random.Random(),
        )
        self.breaker = breaker or CircuitBreaker(
            "llm", failure_threshold=5, reset_timeout=30.0, failure_on=(TransientLlmError,), metrics=metrics
        )
        self.bulkhead = bulkhead or Bulkhead("llm", max_concurrent=16, max_wait=timeout, metrics=metrics)
        self.guard = Policy(breaker=self.breaker, bulkhead=self.bulkhead)
        self.telemetry = telemetry or GenAiTelemetry(provider)

    @property
    def breakers(self) -> list[CircuitBreaker]:
        return [self.breaker]

    def payload(self, messages: Messages, json_schema: dict[str, Any] | None) -> dict[str, Any]:
        body: dict[str, Any] = {"model": self.model_id, "messages": messages, "temperature": 0, "max_tokens": 512}
        if json_schema is not None:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "answer", "schema": json_schema, "strict": True},
            }
        return body

    def _attempt(self, messages: Messages, json_schema: dict[str, Any] | None, call: GenAiCall | None = None) -> str:
        """One HTTP call. Raises TransientLlmError for what is worth retrying, LlmError for what is not."""
        if call is not None:
            call.attempts += 1
        try:
            response = self.http.post("/chat/completions", json=self.payload(messages, json_schema))
        except httpx.TimeoutException:
            raise TransientLlmError("timeout") from None
        except httpx.TransportError as exc:
            raise TransientLlmError(f"transport error: {exc}") from None
        if response.status_code == 429 or response.status_code >= 500:
            raise TransientLlmError(f"HTTP {response.status_code}")
        if response.status_code >= 400:
            raise LlmError(f"HTTP {response.status_code}: {response.text[:200]}")
        try:
            body = response.json()
            content = str(body["choices"][0]["message"]["content"])
        except (ValueError, KeyError, IndexError, TypeError):
            raise TransientLlmError("malformed chat-completions answer") from None
        if call is not None:
            call.record_usage(body)
        return content

    def complete(self, messages: Messages, json_schema: dict[str, Any] | None = None) -> str:
        url = self.http.base_url
        with self.telemetry.chat(
            self.model_id,
            temperature=0,
            max_tokens=512,
            output_type="json" if json_schema is not None else "text",
            server_address=url.host or None,
            server_port=url.port,
        ) as call:
            try:
                return self.retry.call(self.guard.call, self._attempt, messages, json_schema, call)
            except TransientLlmError as exc:
                call.error(exc, "timeout" if "timeout" in str(exc) else type(exc).__name__)
                raise LlmError(f"no answer after {self.retries + 1} attempts ({exc})") from exc
            except CircuitOpenError as exc:
                call.error(exc, "circuit_open")
                raise LlmUnavailable(str(exc)) from exc
            except BulkheadFullError as exc:
                call.error(exc, "bulkhead_full")
                raise LlmUnavailable(str(exc)) from exc

    def close(self) -> None:
        self.http.close()


class StandInLlm:
    """STAND-IN, NOT A LANGUAGE MODEL. Deterministic rules that return what the model is asked for:
    the NOTAM JSON from regular expressions, and the briefing from the fixed template."""

    model_id = "stand-in-rules"

    def __init__(self) -> None:
        self.calls = 0

    def complete(self, messages: Messages, json_schema: dict[str, Any] | None = None) -> str:
        self.calls += 1
        pid = prompts.prompt_id(messages) or ""
        if pid.startswith("notam-"):
            return json.dumps(standin.parse(prompts.notam_text(messages)))
        if pid.startswith("briefing-"):
            from crewops.briefing.facts import FactSheet
            from crewops.briefing.template import render

            audience, facts = prompts.briefing_request(messages)
            return render(FactSheet.model_validate(facts), audience)
        raise LlmError(f"the stand-in does not know prompt {pid or '(none)'}")


class TransformersLlm:  # pragma: no cover - needs the model weights from Hugging Face (tests marked real_llm)
    """Qwen2.5-0.5B-Instruct (Apache 2.0) on CPU through Hugging Face transformers, loaded on first use."""

    def __init__(self, model_name: str = "Qwen/Qwen2.5-0.5B-Instruct", max_new_tokens: int = 384) -> None:
        self.model_id = model_name
        self.max_new_tokens = max_new_tokens
        self._model: Any = None
        self._tokenizer: Any = None

    def _load(self) -> None:
        if self._model is None:
            from transformers import AutoModelForCausalLM, AutoTokenizer

            self._tokenizer = AutoTokenizer.from_pretrained(self.model_id)
            self._model = AutoModelForCausalLM.from_pretrained(self.model_id)
            self._model.eval()

    def complete(self, messages: Messages, json_schema: dict[str, Any] | None = None) -> str:
        self._load()
        if json_schema is not None:
            messages = [
                *messages,
                {
                    "role": "system",
                    "content": "Answer with JSON only, matching this JSON Schema: " + json.dumps(json_schema),
                },
            ]
        prompt = self._tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        inputs = self._tokenizer(prompt, return_tensors="pt")
        output = self._model.generate(**inputs, max_new_tokens=self.max_new_tokens, do_sample=False)
        return self._tokenizer.decode(output[0][inputs["input_ids"].shape[1] :], skip_special_tokens=True)


def make_backend(settings: Settings | None = None, metrics: Metrics | None = None) -> ChatBackend:
    """LLM_MODEL=stand-in (default) -> rules; LLM_MODEL=transformers:<name> -> local model;
    any other model name -> the OpenAI-compatible server at LLM_BASE_URL, behind retry, breaker and bulkhead."""
    settings = settings or Settings()
    model = settings.llm_model
    if model.startswith("transformers:"):
        return TransformersLlm(model.split(":", 1)[1] or "Qwen/Qwen2.5-0.5B-Instruct")
    if model in ("", "stand-in") and not settings.llm_base_url:
        return StandInLlm()
    breaker = CircuitBreaker(
        "llm",
        failure_threshold=settings.breaker_failures,
        reset_timeout=settings.breaker_reset_s,
        failure_on=(TransientLlmError,),
        metrics=metrics,
    )
    bulkhead = Bulkhead(
        "llm", max_concurrent=settings.llm_max_concurrency, max_wait=settings.llm_timeout_s, metrics=metrics
    )
    return LlmClient(
        settings.llm_base_url,
        model,
        timeout=settings.llm_timeout_s,
        retries=settings.llm_retries,
        api_key=os.environ.get("LLM_API_KEY") or None,
        breaker=breaker,
        bulkhead=bulkhead,
        metrics=metrics,
        provider=os.environ.get("LLM_PROVIDER", "vllm"),
    )
