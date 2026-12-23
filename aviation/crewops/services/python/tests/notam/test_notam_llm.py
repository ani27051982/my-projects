# Author: Animesh Kumar Dubey
import json
import os
import socket
import threading
import time

import httpx
import pytest
from notam_fakes import RWY

from crewops.common.config import Settings
from crewops.notam import prompts
from crewops.notam.llm import (
    LlmClient,
    LlmError,
    StandInLlm,
    TransformersLlm,
    complete_json,
    make_backend,
    parse_json,
)
from crewops.notam.schema import llm_json_schema


def chat_answer(content: str) -> dict:
    return {
        "id": "x",
        "object": "chat.completion",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}}],
    }


def test_parse_json_variants():
    assert parse_json('{"a": 1}') == {"a": 1}
    assert parse_json('```json\n{"a": 2}\n```') == {"a": 2}
    assert parse_json('Sure: {"a": 3} done') == {"a": 3}
    for bad in ("no json here", "{broken", "[1, 2]", "{not: json}"):
        with pytest.raises(LlmError):
            parse_json(bad)


def test_complete_json_retries_a_non_json_reply():
    class Flaky:
        model_id = "flaky"

        def __init__(self):
            self.n = 0

        def complete(self, messages, json_schema=None):
            self.n += 1
            return "oops" if self.n == 1 else '{"ok": true}'

    assert complete_json(Flaky(), [], {}) == {"ok": True}

    class Never(Flaky):
        def complete(self, messages, json_schema=None):
            return "never json"

    with pytest.raises(LlmError):
        complete_json(Never(), [], {}, attempts=2)


def mock_client(handler, **kwargs) -> LlmClient:
    return LlmClient("http://fake/v1", "qwen", transport=httpx.MockTransport(handler), sleep=lambda s: None, **kwargs)


def test_client_sends_json_schema_and_reads_the_answer():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json=chat_answer('{"x": 1}'))

    client = mock_client(handler, api_key="k")
    assert client.complete([{"role": "user", "content": "hi"}], {"type": "object"}) == '{"x": 1}'
    assert seen["url"] == "http://fake/v1/chat/completions"
    assert seen["body"]["response_format"]["type"] == "json_schema"
    assert seen["body"]["temperature"] == 0 and seen["auth"] == "Bearer k"
    assert "response_format" not in client.payload([], None)
    client.close()


def test_client_retries_5xx_timeouts_and_bad_bodies_then_succeeds():
    replies = iter(["500", "timeout", "transport", "garbage", "ok"])

    def handler(request):
        kind = next(replies)
        if kind == "timeout":
            raise httpx.ReadTimeout("slow", request=request)
        if kind == "transport":
            raise httpx.ConnectError("refused", request=request)
        if kind == "500":
            return httpx.Response(503)
        if kind == "garbage":
            return httpx.Response(200, json={"nothing": True})
        return httpx.Response(200, json=chat_answer("fine"))

    sleeps = []
    client = LlmClient(
        "http://fake/v1", "m", retries=4, transport=httpx.MockTransport(handler), sleep=sleeps.append, jitter="none"
    )
    assert client.complete([]) == "fine"
    assert sleeps == [0.5, 1.0, 2.0, 4.0]


def test_client_gives_up_after_retries_and_fails_fast_on_4xx():
    client = mock_client(lambda r: httpx.Response(429), retries=2)
    with pytest.raises(LlmError, match="3 attempts"):
        client.complete([])
    client = mock_client(lambda r: httpx.Response(400, text="bad request"))
    with pytest.raises(LlmError, match="HTTP 400"):
        client.complete([])
    with pytest.raises(ValueError):
        LlmClient("", "m")


def test_stand_in_answers_notam_and_refuses_unknown_prompts():
    backend = StandInLlm()
    out = json.loads(backend.complete(prompts.notam_messages(RWY, "notam-v1"), llm_json_schema()))
    assert out["runway"] == "04L/22R" and backend.calls == 1
    with pytest.raises(LlmError):
        backend.complete([{"role": "system", "content": "hello"}, {"role": "user", "content": "x"}])
    with pytest.raises(KeyError):
        prompts.notam_messages(RWY, "notam-v0")
    with pytest.raises(KeyError):
        prompts.briefing_messages({}, "crew", "briefing-v0")
    assert prompts.prompt_id([{"role": "user", "content": "x"}]) is None
    assert prompts.notam_text([{"role": "user", "content": "raw text"}]) == "raw text"


def test_make_backend_choices():
    assert isinstance(make_backend(Settings(llm_model="stand-in", llm_base_url="")), StandInLlm)
    client = make_backend(Settings(llm_model="qwen2.5-7b", llm_base_url="http://vllm:8000/v1"))
    assert isinstance(client, LlmClient) and client.model_id == "qwen2.5-7b"
    local = make_backend(Settings(llm_model="transformers:", llm_base_url=""))
    assert isinstance(local, TransformersLlm) and local.model_id == "Qwen/Qwen2.5-0.5B-Instruct"
    assert local._model is None  # nothing is loaded until the first call


# A local OpenAI-compatible server (FastAPI + uvicorn on a free port) that answers with the stand-in -------
def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def fake_openai_server():
    import uvicorn
    from fastapi import FastAPI

    app = FastAPI()
    backend = StandInLlm()
    requests: list[dict] = []

    @app.post("/v1/chat/completions")
    def chat(body: dict) -> dict:
        requests.append(body)
        return chat_answer(backend.complete(body["messages"], body.get("response_format")))

    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}/v1", requests
    server.should_exit = True
    thread.join(5)


def test_client_against_a_local_openai_compatible_server(fake_openai_server):
    url, requests = fake_openai_server
    client = LlmClient(url, "fake-qwen", timeout=5)
    answer = complete_json(client, prompts.notam_messages(RWY, "notam-v1"), llm_json_schema())
    assert answer["airport"] == "KJFK" and answer["runway"] == "04L/22R"
    assert requests[-1]["model"] == "fake-qwen"
    assert requests[-1]["response_format"]["json_schema"]["schema"]["required"]
    client.close()


@pytest.mark.real_llm
@pytest.mark.skipif(not os.environ.get("CREWOPS_REAL_LLM"), reason="needs Qwen2.5-0.5B-Instruct from Hugging Face")
def test_real_qwen_reads_a_runway_closure():  # pragma: no cover - CI only
    backend = TransformersLlm()
    answer = complete_json(backend, prompts.notam_messages(RWY, "notam-v1"), llm_json_schema(), attempts=3)
    assert answer["airport"] == "KJFK"


def test_a_single_attempt_works_without_a_telemetry_call():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content)["model"])
        return httpx.Response(200, json=chat_answer("direct"))

    client = mock_client(handler)
    assert client._attempt([{"role": "user", "content": "hi"}], None) == "direct"
    assert seen == ["qwen"]
    client.close()
