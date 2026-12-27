# Author: Animesh Kumar Dubey
"""Provider adapter tests with deterministic in-process API responses."""

import sys
from types import SimpleNamespace

import httpx
import numpy as np
import openai
import pytest
from pydantic import BaseModel

from app.context import call_context
from app.providers import (
    AIProviderError,
    HuggingFaceEmbedder,
    ModelAnswerError,
    OpenAIChatModel,
    OpenAIEmbedder,
    ProviderConfigurationError,
    _load_sentence_transformer,
    build_embedder,
    build_language_model,
    configured_embedding_dimension,
    wait_until_ready,
)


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
    return build_language_model("openai")


def test_provider_requires_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(AIProviderError, match="not configured"):
        build_language_model("openai")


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
    adapter(monkeypatch)
    monkeypatch.setenv("EMBEDDING_PROVIDER", "openai")
    instance = build_embedder()
    assert instance.embed("hello") == [0.1, 0.2]
    instance._client.embeddings.create = lambda **kwargs: (_ for _ in ()).throw(RuntimeError())
    with pytest.raises(AIProviderError, match="Embedding provider request failed"):
        instance.embed("hello")


# Split construction: chat model and embedder per provider.


class RecordingClient:
    """Fake OpenAI client that records the chat request and the constructor arguments."""

    def __init__(self, content='{"answer":"ok"}', **kwargs):
        self.kwargs = kwargs
        self.requests = []
        self.content = content
        self.chat = self
        self.completions = self
        self.embeddings = FakeEmbeddings()

    def create(self, **request):
        self.requests.append(request)
        message = type("Msg", (), {"content": self.content})()
        return type("Response", (), {"choices": [type("Choice", (), {"message": message})()]})()


def capture_clients(monkeypatch):
    clients = []

    def factory(**kwargs):
        clients.append(RecordingClient(**kwargs))
        return clients[-1]

    monkeypatch.setattr("app.providers.OpenAI", factory)
    return clients


def clear_provider_env(monkeypatch):
    for name in (
        "OPENAI_API_KEY",
        "LLM_BASE_URL",
        "EMBEDDING_BASE_URL",
        "LLM_PROVIDER",
        "LLM_MODEL",
        "VLLM_BASE_URL",
        "VLLM_API_KEY",
        "EMBEDDING_PROVIDER",
        "EMBEDDING_MODEL",
        "EMBEDDING_DIMENSION",
        "EMBEDDING_DEVICE",
    ):
        monkeypatch.delenv(name, raising=False)


def test_openai_chat_model_uses_json_mode_by_default(monkeypatch):
    clear_provider_env(monkeypatch)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    clients = capture_clients(monkeypatch)
    model = build_language_model()
    assert model.model_name == "gpt-4o-mini"
    assert model.generate("s", "u", Reply) == Reply(answer="ok")
    request = clients[0].requests[0]
    assert request["response_format"] == {"type": "json_object"}
    assert "timeout" not in request  # The client's own limit counts.
    assert clients[0].kwargs["base_url"] is None
    assert clients[0].kwargs["max_retries"] == 0  # The model asks again itself, in time.


def test_vllm_model_needs_no_openai_key_and_sends_the_schema(monkeypatch):
    clear_provider_env(monkeypatch)
    monkeypatch.setenv("LLM_PROVIDER", "vllm")
    monkeypatch.setenv("VLLM_BASE_URL", "http://vllm.unit:8000/v1")
    clients = capture_clients(monkeypatch)
    model = build_language_model()
    assert model.model_name == "Qwen/Qwen2.5-7B-Instruct"
    assert model.generate("system", "user", Reply) == Reply(answer="ok")
    request = clients[0].requests[0]
    assert request["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "Reply", "schema": Reply.model_json_schema()},
    }
    assert "JSON Schema" in request["messages"][0]["content"]  # The prompt still carries it.
    assert clients[0].kwargs["base_url"] == "http://vllm.unit:8000/v1"
    assert clients[0].kwargs["api_key"] == "not-required"


def test_vllm_uses_configured_model_and_key(monkeypatch):
    clear_provider_env(monkeypatch)
    monkeypatch.setenv("LLM_MODEL", "meta-llama/Llama-3.1-8B-Instruct")
    monkeypatch.setenv("VLLM_BASE_URL", "http://vllm.unit:8000/v1")
    monkeypatch.setenv("VLLM_API_KEY", "vllm-secret")
    clients = capture_clients(monkeypatch)
    model = build_language_model("vllm")
    assert model.model_name == "meta-llama/Llama-3.1-8B-Instruct"
    assert clients[0].kwargs["api_key"] == "vllm-secret"


def test_vllm_requires_base_url(monkeypatch):
    clear_provider_env(monkeypatch)
    monkeypatch.setenv("LLM_PROVIDER", "vllm")
    with pytest.raises(ProviderConfigurationError, match="VLLM_BASE_URL"):
        build_language_model()


@pytest.mark.parametrize("setting", [("LLM_PROVIDER", "anthropic"), ("EMBEDDING_PROVIDER", "x")])
def test_unknown_providers_are_rejected(monkeypatch, setting):
    clear_provider_env(monkeypatch)
    monkeypatch.setenv(*setting)
    with pytest.raises(ProviderConfigurationError, match="must be one of"):
        build_language_model() if setting[0] == "LLM_PROVIDER" else build_embedder()


def test_explicit_unknown_llm_provider_is_rejected():
    with pytest.raises(ProviderConfigurationError, match="must be one of"):
        build_language_model("mystery")


def test_openai_embedder_is_built_from_environment(monkeypatch):
    clear_provider_env(monkeypatch)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    capture_clients(monkeypatch)
    embedder = build_embedder()
    assert isinstance(embedder, OpenAIEmbedder)
    assert embedder.embed("hello") == [0.1, 0.2]


def test_openai_embedder_requires_key(monkeypatch):
    clear_provider_env(monkeypatch)
    with pytest.raises(AIProviderError, match="not configured"):
        build_embedder()


class FakeSentenceModel:
    def __init__(self, dimension=384, getter="get_sentence_embedding_dimension", fail=False):
        self.dimension = dimension
        self.fail = fail
        self.calls = []
        if getter:
            setattr(self, getter, lambda: self.dimension)

    def encode(self, text, normalize_embeddings, convert_to_numpy):
        self.calls.append((text, normalize_embeddings, convert_to_numpy))
        if self.fail:
            raise RuntimeError("tokenizer exploded with private detail")
        return np.full(self.dimension, 1 / np.sqrt(self.dimension))


def test_huggingface_embedder_returns_normalized_vectors_without_openai(monkeypatch):
    clear_provider_env(monkeypatch)
    monkeypatch.setenv("EMBEDDING_PROVIDER", "huggingface")
    loaded = []
    fake = FakeSentenceModel()
    monkeypatch.setattr(
        "app.providers._load_sentence_transformer",
        lambda name, device: loaded.append((name, device)) or fake,
    )
    # The default dimension follows the provider: 384 for MiniLM.
    assert configured_embedding_dimension() == 384
    embedder = build_embedder()
    assert isinstance(embedder, HuggingFaceEmbedder)
    vector = embedder.embed("Carrier outage in the west")
    assert len(vector) == 384
    assert abs(sum(value * value for value in vector) - 1.0) < 1e-6
    assert fake.calls[-1][1:] == (True, True)
    assert embedder.dimension == 384
    assert loaded == [("sentence-transformers/all-MiniLM-L6-v2", "cpu")]


def test_build_embedder_uses_configured_huggingface_model_and_device(monkeypatch):
    clear_provider_env(monkeypatch)
    monkeypatch.setenv("EMBEDDING_PROVIDER", "huggingface")
    monkeypatch.setenv("EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5")
    monkeypatch.setenv("EMBEDDING_DIMENSION", "384")
    monkeypatch.setenv("EMBEDDING_DEVICE", "cuda")
    loaded = []
    monkeypatch.setattr(
        "app.providers._load_sentence_transformer",
        lambda name, device: loaded.append((name, device)) or FakeSentenceModel(),
    )
    assert build_embedder().model_name == "BAAI/bge-small-en-v1.5"
    assert loaded == [("BAAI/bge-small-en-v1.5", "cuda")]


def test_huggingface_dimension_mismatch_fails_fast():
    with pytest.raises(ProviderConfigurationError, match="EMBEDDING_DIMENSION=1536 does not match"):
        HuggingFaceEmbedder(expected_dimension=1536, loader=lambda name, dev: FakeSentenceModel())


@pytest.mark.parametrize("getter", ["get_embedding_dimension", None])
def test_huggingface_dimension_is_probed_when_getter_differs(getter):
    model = FakeSentenceModel(dimension=8, getter=getter)
    embedder = HuggingFaceEmbedder("tiny", 8, loader=lambda name, device: model)
    assert len(embedder.embed("x")) == 8


def test_huggingface_embed_errors_are_sanitized():
    model = FakeSentenceModel()
    embedder = HuggingFaceEmbedder(loader=lambda name, device: model)
    model.fail = True
    with pytest.raises(AIProviderError, match="Embedding provider request failed") as error:
        embedder.embed("hello")
    assert "private detail" not in str(error.value)


@pytest.mark.parametrize(("raw", "message"), [("abc", "integer"), ("0", "positive")])
def test_embedding_dimension_must_be_a_positive_integer(monkeypatch, raw, message):
    clear_provider_env(monkeypatch)
    monkeypatch.setenv("EMBEDDING_DIMENSION", raw)
    with pytest.raises(ProviderConfigurationError, match=message):
        configured_embedding_dimension()


def test_default_dimension_for_openai_is_unchanged(monkeypatch):
    clear_provider_env(monkeypatch)
    assert configured_embedding_dimension() == 1536


def test_sentence_transformers_is_imported_lazily(monkeypatch):
    class FakeModule:
        class SentenceTransformer:
            def __init__(self, name, device):
                self.name, self.device = name, device

    monkeypatch.setitem(sys.modules, "sentence_transformers", FakeModule)
    model = _load_sentence_transformer("some/model", "cpu")
    assert (model.name, model.device) == ("some/model", "cpu")


def test_missing_sentence_transformers_gives_a_clear_error(monkeypatch):
    monkeypatch.setitem(sys.modules, "sentence_transformers", None)
    with pytest.raises(ProviderConfigurationError, match="requirements-ml.txt"):
        _load_sentence_transformer("some/model", "cpu")


def test_the_ai_gateway_adds_the_key_itself(monkeypatch):
    clear_provider_env(monkeypatch)
    monkeypatch.setenv("LLM_BASE_URL", "http://ai-gateway:1975/v1")
    monkeypatch.setenv("EMBEDDING_BASE_URL", "http://ai-gateway:1975/v1")
    clients = capture_clients(monkeypatch)
    assert build_language_model(model="agent-backup", retries=0).model_name == "agent-backup"
    build_embedder()
    assert [client.kwargs["base_url"] for client in clients] == ["http://ai-gateway:1975/v1"] * 2
    assert [client.kwargs["max_retries"] for client in clients] == [0, 0]  # We ask again ourselves.
    assert "key" not in clients[0].kwargs["api_key"]


def unwell(status):
    response = httpx.Response(status, request=httpx.Request("POST", "http://model.unit"))
    return openai.APIStatusError("unwell", response=response, body=None)


NO_ANSWER = openai.APITimeoutError(request=httpx.Request("POST", "http://model.unit"))


class Unsteady(FakeChat):
    """Fails with the given errors first, each after some seconds, and then answers."""

    def __init__(self, clock, *errors, takes=0.0):
        super().__init__()
        self.clock, self.errors, self.takes, self.timeouts = clock, list(errors), takes, []

    def create(self, **kwargs):
        self.timeouts.append(kwargs.get("timeout"))
        self.clock[0] += self.takes
        if self.errors:
            raise self.errors.pop(0)
        return super().create(**kwargs)


@pytest.fixture
def clock(monkeypatch):
    now = [100.0]
    watch = SimpleNamespace(
        monotonic=lambda: now[0], sleep=lambda seconds: now.__setitem__(0, now[0] + seconds)
    )
    monkeypatch.setattr("app.providers.time", watch)
    return now


def asking(chat, retries=1):
    client = type("Client", (), {"chat": chat})()
    return OpenAIChatModel(client, "unit", retries=retries)


@pytest.mark.parametrize("error", [NO_ANSWER, unwell(429), unwell(503)])
def test_a_second_try_fits_into_the_time_of_the_step(clock, monkeypatch, error):
    monkeypatch.setenv("REQUEST_TIMEOUT_SECONDS", "30")
    chat = Unsteady(clock, error, takes=30)
    assert asking(chat).generate("s", "u", Reply, timeout=50).answer == "ok"
    first, second = chat.timeouts
    assert first == 30
    assert second < 20  # What is left of the 50 seconds.


def test_no_second_try_without_time_without_retries_or_without_hope(clock):
    late = Unsteady(clock, NO_ANSWER, takes=30)
    alone = Unsteady(clock, NO_ANSWER)
    refused = Unsteady(clock, unwell(401))
    for model, seconds in ((asking(late), 30), (asking(alone, 0), 50), (asking(refused), 50)):
        with pytest.raises(AIProviderError):
            model.generate("s", "u", Reply, timeout=seconds)
    assert len(late.timeouts) == len(alone.timeouts) == len(refused.timeouts) == 1


def test_a_second_try_needs_no_time_limit(clock):
    chat = Unsteady(clock, NO_ANSWER)
    assert asking(chat).generate("s", "u", Reply).answer == "ok"
    assert chat.timeouts == [None, None]


class UnsteadyEmbeddings(Unsteady):
    """The same, for text that becomes a vector."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.completions = self

    def create(self, **request):
        super().create(**request)
        return FakeEmbeddings().create()


def test_an_embedding_call_ends_with_the_step(clock, monkeypatch):
    monkeypatch.setenv("REQUEST_TIMEOUT_SECONDS", "30")
    monkeypatch.setattr("app.context.time", SimpleNamespace(monotonic=lambda: clock[0]))
    slow = UnsteadyEmbeddings(clock, NO_ANSWER, takes=30)
    embedder = OpenAIEmbedder(type("Client", (), {"embeddings": slow})(), "unit", retries=1)
    with call_context("t1", 50):
        assert embedder.embed("hello") == [0.1, 0.2]
    first, second = slow.timeouts
    assert first == 30
    assert second < 20  # What is left of the 50 seconds.

    with call_context("t1", 0.5), pytest.raises(AIProviderError, match="ran out of time"):
        embedder.embed("hello")
    assert len(slow.timeouts) == 2


@pytest.mark.parametrize("content", ['{"answer":"ok"}', "nonsense", None])
def test_tokens_are_counted_also_when_the_answer_is_useless(content):
    client = RecordingClient(content)
    usage = type("Usage", (), {"total_tokens": 321})()
    answer = client.create
    client.create = lambda **request: setattr(r := answer(**request), "usage", usage) or r
    spent = []
    model = OpenAIChatModel(client, "m", on_usage=spent.append)
    if content == '{"answer":"ok"}':
        assert model.generate("s", "u", Reply, timeout=500) == Reply(answer="ok")
        assert client.requests[0]["timeout"] == 30  # Never longer than the usual limit.
    else:
        with pytest.raises(ModelAnswerError):
            model.generate("s", "u", Reply, timeout=4)
        assert client.requests[0]["timeout"] == 4
    assert spent == [321]


def test_startup_waits_for_the_embedding_model(monkeypatch):
    monkeypatch.setattr("app.providers.time.sleep", lambda seconds: None)

    class Late:
        def __init__(self, failures):
            self.failures = failures

        def embed(self, text):
            self.failures -= 1
            if self.failures >= 0:
                raise AIProviderError("not yet")
            return [0.0]

    assert wait_until_ready(Late(3)) is True
    assert wait_until_ready(Late(10**9), seconds=0.01) is False
