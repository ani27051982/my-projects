# Author: Animesh Kumar Dubey
import json

import httpx
import pytest

from app.reasons import ISO_REASONS, RuleNormaliser, VllmNormaliser


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("Beneficiary account closed", "AC04"),
        ("Correspondent rejected: wrong IBAN", "AC01"),
        ("Account number does not exist", "AC01"),
        ("Account is frozen by bank", "AC06"),
        ("Insufficient balance", "AM04"),
        ("Amount exceeds instant payment limit", "AM02"),
        ("Merchant category not permitted for wallet", "AG01"),
        ("Name mismatch at beneficiary bank", "BE01"),
        ("Duplicate message id", "DUPL"),
        ("Malformed pacs.008", "FF01"),
        ("Held for sanctions review", "RR04"),
        ("Scheme unavailable, try later", "TM01"),
        ("something odd happened", "MS03"),
    ],
)
def test_rules(text, code):
    result = RuleNormaliser().normalise(text)
    assert result.iso_code == code and result.source == "rules"
    assert result.description == ISO_REASONS[code]
    assert result.retryable == (code in {"TM01", "MS03"})


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def _answer(payload):
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["response_format"]["type"] == "json_schema"
        assert body["temperature"] == 0
        content = payload if isinstance(payload, str) else json.dumps(payload)
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    return handler


def test_vllm_success_and_cache():
    calls = []

    def handler(request):
        calls.append(1)
        return _answer({"iso_code": "AC04", "confidence": 0.93})(request)

    n = VllmNormaliser("http://vllm:8000/", "m", client=_client(handler))
    first = n.normalise("Konto geschlossen")
    second = n.normalise("Konto geschlossen")
    assert first.iso_code == "AC04" and first.source == "llm" and second == first
    assert len(calls) == 1


@pytest.mark.parametrize(
    "payload",
    [
        {"iso_code": "ZZZZ", "confidence": 0.9},
        {"iso_code": "AC04", "confidence": 3},
        "not json",
        {"confidence": 0.9},
    ],
)
def test_vllm_bad_answers_fall_back_to_rules(payload):
    n = VllmNormaliser("http://vllm", "m", client=_client(_answer(payload)))
    assert n.normalise("Beneficiary account closed").source == "rules"


def test_vllm_low_confidence_and_http_error_fall_back():
    low = VllmNormaliser(
        "http://vllm", "m", client=_client(_answer({"iso_code": "AC01", "confidence": 0.2}))
    )
    assert low.normalise("timeout").iso_code == "TM01"
    broken = VllmNormaliser("http://vllm", "m", client=_client(lambda r: httpx.Response(503)))
    assert broken.normalise("timeout").source == "rules"
