# Author: Animesh Kumar Dubey
"""Provider adapters for structured LLM output and text embeddings."""

from __future__ import annotations

import json
import os
from typing import Protocol, TypeVar

from openai import OpenAI
from pydantic import BaseModel, ValidationError

ModelT = TypeVar("ModelT", bound=BaseModel)


class AIProviderError(RuntimeError):
    """Safe, provider-independent error for model and embedding failures."""


class LanguageModel(Protocol):
    def generate(self, system_prompt: str, user_prompt: str, response_type: type[ModelT]) -> ModelT:
        """Return a validated structured response."""


class Embedder(Protocol):
    def embed(self, text: str) -> list[float]:
        """Generate one vector for the supplied text."""


class OpenAIAdapter:
    """OpenAI-compatible provider adapter; credentials are read only from the environment."""

    def __init__(self) -> None:
        api_key = os.getenv("OPENAI_API_KEY", "").strip()
        if not api_key:
            raise AIProviderError("Model provider is not configured")
        self._client = OpenAI(
            api_key=api_key,
            timeout=float(os.getenv("REQUEST_TIMEOUT_SECONDS", "30")),
            max_retries=1,
        )
        self._chat_model = os.getenv("LLM_MODEL", "gpt-4o-mini")
        self._embedding_model = os.getenv("EMBEDDING_MODEL", "text-embedding-3-small")

    def generate(self, system_prompt: str, user_prompt: str, response_type: type[ModelT]) -> ModelT:
        try:
            response = self._client.chat.completions.create(
                model=self._chat_model,
                temperature=0,
                response_format={"type": "json_object"},
                messages=[
                    {
                        "role": "system",
                        "content": f"{system_prompt}\n\nReturn one JSON object matching this "
                        f"JSON Schema:\n{json.dumps(response_type.model_json_schema())}",
                    },
                    {"role": "user", "content": user_prompt},
                ],
            )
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

    def embed(self, text: str) -> list[float]:
        try:
            response = self._client.embeddings.create(model=self._embedding_model, input=text)
            return response.data[0].embedding
        except Exception as error:  # Provider exceptions vary; details stay out of API responses.
            raise AIProviderError("Embedding provider request failed") from error
