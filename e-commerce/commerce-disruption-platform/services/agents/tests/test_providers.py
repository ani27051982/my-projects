# Author: Animesh Kumar Dubey
"""Provider adapter tests with deterministic in-process API responses."""

import pytest
from pydantic import BaseModel

from app.providers import AIProviderError, OpenAIAdapter


class Reply(BaseModel):
    answer: str


class FakeChat:
    def __init__(self, content: str | None = '{"answer":"ok"}', error=None):
        self.content = content
        self.error = error
        self.completions = self

    def create(self, **kwargs):
        if self.error:
            raise self.error
        return type(
            "Response",
            (),
            {
                "choices": [
                    type("Choice", (), {"message": type("Msg", (), {"content": self.content})()})()
                ]
            },
        )()


class FakeEmbeddings:
    def create(self, **kwargs):
        return type("Response", (), {"data": [type("Data", (), {"embedding": [0.1, 0.2]})()]})()


def adapter(monkeypatch, *, content='{"answer":"ok"}', error=None):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    fake_client = type(
        "Client", (), {"chat": FakeChat(content, error), "embeddings": FakeEmbeddings()}
    )()
    monkeypatch.setattr("app.providers.OpenAI", lambda **kwargs: fake_client)
    instance = OpenAIAdapter()
    return instance


def test_provider_requires_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(AIProviderError, match="not configured"):
        OpenAIAdapter()


def test_generate_returns_validated_schema(monkeypatch):
    assert adapter(monkeypatch).generate("system", "user", Reply) == Reply(answer="ok")


def test_generate_rejects_schema_mismatch(monkeypatch):
    with pytest.raises(AIProviderError, match="required schema"):
        adapter(monkeypatch, content='{"wrong":"field"}').generate("s", "u", Reply)


def test_generate_rejects_empty_content(monkeypatch):
    with pytest.raises(AIProviderError, match="empty response"):
        adapter(monkeypatch, content=None).generate("s", "u", Reply)


def test_generate_sanitizes_provider_error(monkeypatch):
    with pytest.raises(AIProviderError, match="request failed") as error:
        adapter(monkeypatch, error=RuntimeError("secret details")).generate("s", "u", Reply)
    assert "secret details" not in str(error.value)


def test_embed_returns_vector_and_sanitizes_errors(monkeypatch):
    instance = adapter(monkeypatch)
    assert instance.embed("hello") == [0.1, 0.2]
    instance._client.embeddings.create = lambda **kwargs: (_ for _ in ()).throw(RuntimeError())
    with pytest.raises(AIProviderError, match="Embedding provider request failed"):
        instance.embed("hello")
