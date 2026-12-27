# Author: Animesh Kumar Dubey
"""Provider adapters for structured LLM output and text embeddings.

Language models and embedders are built independently, so any combination works:

* ``LLM_PROVIDER=openai`` (default) or ``vllm`` (an OpenAI-compatible vLLM server serving an open
  model such as ``Qwen/Qwen2.5-7B-Instruct``).
* ``EMBEDDING_PROVIDER=openai`` (default) or ``huggingface`` (sentence-transformers, run locally).

With ``vllm`` plus ``huggingface`` no OpenAI key is needed at all. Heavy libraries
(sentence-transformers and torch) are imported only when the Hugging Face embedder is built.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from typing import Any, Protocol, TypeVar

from openai import APIConnectionError, APIStatusError, OpenAI
from pydantic import BaseModel, ValidationError

from app.context import current

ModelT = TypeVar("ModelT", bound=BaseModel)

LLM_PROVIDERS = ("openai", "vllm")
EMBEDDING_PROVIDERS = ("openai", "huggingface")
DEFAULT_OPENAI_CHAT_MODEL = "gpt-4o-mini"
DEFAULT_VLLM_MODEL = "Qwen/Qwen2.5-7B-Instruct"
DEFAULT_OPENAI_EMBEDDING_MODEL = "text-embedding-3-small"
DEFAULT_HF_EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
DEFAULT_DIMENSIONS = {"openai": 1536, "huggingface": 384}
RETRY_AFTER_SECONDS = 0.5


class AIProviderError(RuntimeError):
    """Safe, provider-independent error for model and embedding failures."""


class ModelAnswerError(AIProviderError):
    """The model answered, but not in the required form."""


class ProviderConfigurationError(AIProviderError):
    """Raised at startup when provider settings are missing or inconsistent."""


class LanguageModel(Protocol):
    def generate(self, system_prompt: str, user_prompt: str, response_type: type[ModelT]) -> ModelT:
        """Return a validated structured response."""


class Embedder(Protocol):
    def embed(self, text: str) -> list[float]:
        """Generate one vector for the supplied text."""


def _timeout() -> float:
    return float(os.getenv("REQUEST_TIMEOUT_SECONDS", "30"))


def _provider_setting(name: str, allowed: tuple[str, ...]) -> str:
    value = os.getenv(name, "").strip().lower() or allowed[0]
    if value not in allowed:
        raise ProviderConfigurationError(f"{name} must be one of: {', '.join(allowed)}")
    return value


def _openai_client(base_url_setting: str = "LLM_BASE_URL") -> OpenAI:
    """OpenAI itself, or the AI gateway at ``base_url_setting``, which adds the provider's key."""
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    base_url = os.getenv(base_url_setting, "").strip() or None
    if not api_key and not base_url:
        raise ProviderConfigurationError("Model provider is not configured")
    return OpenAI(
        api_key=api_key or "added-by-the-gateway",
        base_url=base_url,
        timeout=_timeout(),
        max_retries=0,
    )


def _vllm_client() -> OpenAI:
    base_url = os.getenv("VLLM_BASE_URL", "").strip()
    if not base_url:
        raise ProviderConfigurationError("VLLM_BASE_URL must be set when LLM_PROVIDER=vllm")
    # vLLM accepts any key unless it was started with --api-key; the client needs a value.
    api_key = os.getenv("VLLM_API_KEY", "").strip() or "not-required"
    return OpenAI(api_key=api_key, base_url=base_url, timeout=_timeout(), max_retries=0)


def _ask(
    create: Callable[..., Any], request: dict[str, Any], retries: int, seconds: float | None
) -> Any:
    """The client does not retry by itself, because it cannot know how much time is left."""
    started = time.monotonic()
    left = seconds
    for tries_left in range(retries, -1, -1):
        if left is not None:
            request["timeout"] = min(left, _timeout())
        try:
            return create(**request)
        except (APIConnectionError, APIStatusError) as error:
            status = getattr(error, "status_code", 503)  # No answer at all has no status.
            if seconds is not None:
                left = seconds - (time.monotonic() - started) - RETRY_AFTER_SECONDS
            in_time = left is None or left > 1
            if not (tries_left and in_time and (status in (408, 409, 429) or status >= 500)):
                raise
            time.sleep(RETRY_AFTER_SECONDS)


def system_message(system_prompt: str, response_type: type[BaseModel]) -> str:
    """The instructions, followed by the JSON schema of the wanted answer."""
    schema = json.dumps(response_type.model_json_schema())
    return f"{system_prompt}\n\nReturn one JSON object matching this JSON Schema:\n{schema}"


class OpenAIChatModel:
    """Structured output over any OpenAI-compatible chat endpoint (OpenAI or vLLM)."""

    def __init__(
        self,
        client: Any,
        model: str,
        *,
        strict_schema: bool = False,
        retries: int = 0,
        on_usage: Callable[[int], None] | None = None,
    ) -> None:
        self._client = client
        self._model = model
        self._strict_schema = strict_schema
        self._retries = retries
        self._on_usage = on_usage

    @property
    def model_name(self) -> str:
        return self._model

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        response_type: type[ModelT],
        *,
        timeout: float | None = None,
    ) -> ModelT:
        """``timeout`` is the time for all tries together. It never extends the limit of one."""
        schema = response_type.model_json_schema()
        request: dict[str, Any] = {
            "model": self._model,
            "temperature": 0,
            "messages": [
                {
                    "role": "system",
                    "content": system_message(system_prompt, response_type),
                },
                {"role": "user", "content": user_prompt},
            ],
        }
        if self._strict_schema:
            # vLLM constrains decoding to the schema; the prompt still carries it for the model.
            request["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": response_type.__name__, "schema": schema},
            }
        else:
            request["response_format"] = {"type": "json_object"}
        try:
            response = _ask(self._client.chat.completions.create, request, self._retries, timeout)
            usage = getattr(response, "usage", None)
            if self._on_usage and usage:
                self._on_usage(int(usage.total_tokens or 0))
            content = response.choices[0].message.content
            if not content:
                raise ModelAnswerError("Model returned an empty response")
            return response_type.model_validate_json(content)
        except ValidationError as error:
            raise ModelAnswerError("Model response did not match the required schema") from error
        except AIProviderError:
            raise
        except Exception as error:  # Provider exceptions vary; details stay out of API responses.
            raise AIProviderError("Model provider request failed") from error


class OpenAIEmbedder:
    """Embeddings from the OpenAI API. Inside an agent step all tries end with the step."""

    def __init__(self, client: Any, model: str, *, retries: int = 0) -> None:
        self._client = client
        self._model = model
        self._retries = retries

    def embed(self, text: str) -> list[float]:
        context = current()
        left = context.seconds_left() if context else None
        if left is not None and left <= 1:
            raise AIProviderError("The step ran out of time")
        request = {"model": self._model, "input": text}
        try:
            response = _ask(self._client.embeddings.create, request, self._retries, left)
            return response.data[0].embedding
        except Exception as error:  # Provider exceptions vary; details stay out of API responses.
            raise AIProviderError("Embedding provider request failed") from error


def _load_sentence_transformer(model_name: str, device: str) -> Any:
    """Import sentence-transformers only when the Hugging Face embedder is actually used."""
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError as error:
        raise ProviderConfigurationError(
            "EMBEDDING_PROVIDER=huggingface needs the optional ML dependencies "
            "(pip install -r requirements-ml.txt)"
        ) from error
    return SentenceTransformer(model_name, device=device)


class HuggingFaceEmbedder:
    """Local sentence-transformers embeddings with L2-normalized vectors."""

    def __init__(
        self,
        model_name: str = DEFAULT_HF_EMBEDDING_MODEL,
        expected_dimension: int = DEFAULT_DIMENSIONS["huggingface"],
        *,
        device: str = "cpu",
        loader: Callable[[str, str], Any] | None = None,
    ) -> None:
        self.model_name = model_name
        self._model = (loader or _load_sentence_transformer)(model_name, device)
        getter = getattr(self._model, "get_sentence_embedding_dimension", None) or getattr(
            self._model, "get_embedding_dimension", None
        )
        actual = getter() if getter else None
        if actual is None:
            actual = len(self._encode("dimension probe"))
        if int(actual) != expected_dimension:
            raise ProviderConfigurationError(
                f"EMBEDDING_DIMENSION={expected_dimension} does not match the output dimension "
                f"{actual} of embedding model {model_name}; set EMBEDDING_DIMENSION={actual} "
                "and use a Qdrant collection created with that size"
            )
        self.dimension = expected_dimension

    def _encode(self, text: str) -> list[float]:
        vector = self._model.encode(text, normalize_embeddings=True, convert_to_numpy=True)
        return [float(value) for value in vector]

    def embed(self, text: str) -> list[float]:
        try:
            return self._encode(text)
        except Exception as error:  # Library exceptions vary; details stay out of API responses.
            raise AIProviderError("Embedding provider request failed") from error


def wait_until_ready(embedder: Embedder, seconds: float = 60.0) -> bool:
    """The AI gateway may start after this service. Returns whether it answered in time."""
    ends_at = time.monotonic() + seconds
    while True:
        try:
            embedder.embed("Are you there?")
            return True
        except AIProviderError:
            if time.monotonic() >= ends_at:
                return False
            time.sleep(1)


def configured_embedding_dimension() -> int:
    """EMBEDDING_DIMENSION if set, otherwise the default of the selected embedding provider."""
    provider = _provider_setting("EMBEDDING_PROVIDER", EMBEDDING_PROVIDERS)
    raw = os.getenv("EMBEDDING_DIMENSION", "").strip()
    if not raw:
        return DEFAULT_DIMENSIONS[provider]
    try:
        value = int(raw)
    except ValueError as error:
        raise ProviderConfigurationError("EMBEDDING_DIMENSION must be an integer") from error
    if value <= 0:
        raise ProviderConfigurationError("EMBEDDING_DIMENSION must be positive")
    return value


def build_language_model(
    provider: str | None = None,
    *,
    model: str | None = None,
    retries: int = 1,
    on_usage: Callable[[int], None] | None = None,
) -> OpenAIChatModel:
    """Build the chat model named by ``provider``, or selected by LLM_PROVIDER.

    ``model`` replaces LLM_MODEL, for example for the second model of a failover pair.
    """
    if provider is None:
        provider = _provider_setting("LLM_PROVIDER", LLM_PROVIDERS)
    elif provider not in LLM_PROVIDERS:
        raise ProviderConfigurationError(f"LLM provider must be one of: {', '.join(LLM_PROVIDERS)}")
    model = model or os.getenv("LLM_MODEL", "").strip()
    if provider == "vllm":
        return OpenAIChatModel(
            _vllm_client(),
            model or DEFAULT_VLLM_MODEL,
            strict_schema=True,
            retries=retries,
            on_usage=on_usage,
        )
    return OpenAIChatModel(
        _openai_client(),
        model or DEFAULT_OPENAI_CHAT_MODEL,
        retries=retries,
        on_usage=on_usage,
    )


def build_embedder() -> Embedder:
    """Build the embedder selected by EMBEDDING_PROVIDER; fail fast on a dimension mismatch."""
    provider = _provider_setting("EMBEDDING_PROVIDER", EMBEDDING_PROVIDERS)
    dimension = configured_embedding_dimension()
    if provider == "huggingface":
        return HuggingFaceEmbedder(
            os.getenv("EMBEDDING_MODEL", "").strip() or DEFAULT_HF_EMBEDDING_MODEL,
            dimension,
            device=os.getenv("EMBEDDING_DEVICE", "").strip() or "cpu",
        )
    model = os.getenv("EMBEDDING_MODEL", "").strip() or DEFAULT_OPENAI_EMBEDDING_MODEL
    return OpenAIEmbedder(_openai_client("EMBEDDING_BASE_URL"), model, retries=1)
