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
from collections.abc import Callable
from typing import Any, Protocol, TypeVar

from openai import OpenAI
from pydantic import BaseModel, ValidationError

ModelT = TypeVar("ModelT", bound=BaseModel)

LLM_PROVIDERS = ("openai", "vllm")
EMBEDDING_PROVIDERS = ("openai", "huggingface")
DEFAULT_OPENAI_CHAT_MODEL = "gpt-4o-mini"
DEFAULT_VLLM_MODEL = "Qwen/Qwen2.5-7B-Instruct"
DEFAULT_OPENAI_EMBEDDING_MODEL = "text-embedding-3-small"
DEFAULT_HF_EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
DEFAULT_DIMENSIONS = {"openai": 1536, "huggingface": 384}


class AIProviderError(RuntimeError):
    """Safe, provider-independent error for model and embedding failures."""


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


def _openai_client() -> OpenAI:
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        raise ProviderConfigurationError("Model provider is not configured")
    return OpenAI(api_key=api_key, timeout=_timeout(), max_retries=1)


def _vllm_client() -> OpenAI:
    base_url = os.getenv("VLLM_BASE_URL", "").strip()
    if not base_url:
        raise ProviderConfigurationError("VLLM_BASE_URL must be set when LLM_PROVIDER=vllm")
    # vLLM accepts any key unless it was started with --api-key; the client needs a value.
    api_key = os.getenv("VLLM_API_KEY", "").strip() or "not-required"
    return OpenAI(api_key=api_key, base_url=base_url, timeout=_timeout(), max_retries=1)


class OpenAIChatModel:
    """Structured output over any OpenAI-compatible chat endpoint (OpenAI or vLLM)."""

    def __init__(self, client: Any, model: str, *, guided_json: bool = False) -> None:
        self._client = client
        self._model = model
        self._guided_json = guided_json

    @property
    def model_name(self) -> str:
        return self._model

    def generate(self, system_prompt: str, user_prompt: str, response_type: type[ModelT]) -> ModelT:
        schema = response_type.model_json_schema()
        request: dict[str, Any] = {
            "model": self._model,
            "temperature": 0,
            "messages": [
                {
                    "role": "system",
                    "content": f"{system_prompt}\n\nReturn one JSON object matching this "
                    f"JSON Schema:\n{json.dumps(schema)}",
                },
                {"role": "user", "content": user_prompt},
            ],
        }
        if self._guided_json:
            # vLLM constrains decoding to the schema; the prompt still carries it for the model.
            request["extra_body"] = {"guided_json": schema}
        else:
            request["response_format"] = {"type": "json_object"}
        try:
            response = self._client.chat.completions.create(**request)
            content = response.choices[0].message.content
            if not content:
                raise AIProviderError("Model returned an empty response")
            return response_type.model_validate_json(content)
        except ValidationError as error:
            raise AIProviderError("Model response did not match the required schema") from error
        except AIProviderError:
            raise
        except Exception as error:  # Provider exceptions vary; details stay out of API responses.
            raise AIProviderError("Model provider request failed") from error


class OpenAIEmbedder:
    """Embeddings from the OpenAI API."""

    def __init__(self, client: Any, model: str) -> None:
        self._client = client
        self._model = model

    def embed(self, text: str) -> list[float]:
        try:
            response = self._client.embeddings.create(model=self._model, input=text)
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


def build_language_model(provider: str | None = None) -> OpenAIChatModel:
    """Build the chat model named by ``provider``, or selected by LLM_PROVIDER."""
    if provider is None:
        provider = _provider_setting("LLM_PROVIDER", LLM_PROVIDERS)
    elif provider not in LLM_PROVIDERS:
        raise ProviderConfigurationError(f"LLM provider must be one of: {', '.join(LLM_PROVIDERS)}")
    if provider == "vllm":
        model = os.getenv("LLM_MODEL", "").strip() or DEFAULT_VLLM_MODEL
        return OpenAIChatModel(_vllm_client(), model, guided_json=True)
    model = os.getenv("LLM_MODEL", "").strip() or DEFAULT_OPENAI_CHAT_MODEL
    return OpenAIChatModel(_openai_client(), model)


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
    return OpenAIEmbedder(_openai_client(), model)


class OpenAIAdapter:
    """Backwards-compatible OpenAI adapter offering both chat and embeddings."""

    def __init__(self) -> None:
        client = _openai_client()
        self._client = client
        self._chat = OpenAIChatModel(client, os.getenv("LLM_MODEL", DEFAULT_OPENAI_CHAT_MODEL))
        self._embedder = OpenAIEmbedder(
            client, os.getenv("EMBEDDING_MODEL", DEFAULT_OPENAI_EMBEDDING_MODEL)
        )

    def generate(self, system_prompt: str, user_prompt: str, response_type: type[ModelT]) -> ModelT:
        return self._chat.generate(system_prompt, user_prompt, response_type)

    def embed(self, text: str) -> list[float]:
        return self._embedder.embed(text)
