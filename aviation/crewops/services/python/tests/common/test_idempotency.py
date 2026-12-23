# Author: Animesh Kumar Dubey
"""The Idempotency-Key header: replay, reuse with another request, a key still running, Redis sharing."""

from __future__ import annotations

import sys
import threading
from pathlib import Path

import pytest
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient

from crewops.common.idempotency import IdempotencyError, IdempotencyStore, fingerprint, parse_key, respond

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "notam"))
from notam_fakes import FakeRedis  # noqa: E402


def test_parse_key_accepts_structured_string_and_bare_token():
    assert parse_key('"8e03978e-40d5-43e8-bc93-6894a57f9324"') == "8e03978e-40d5-43e8-bc93-6894a57f9324"
    assert parse_key(" abc ") == "abc"
    for bad in ('""', "x" * 256, 'a"b', "tab\there"):
        with pytest.raises(IdempotencyError) as err:
            parse_key(bad)
        assert err.value.status == 400
    assert fingerprint({"a": 1, "b": 2}) == fingerprint({"b": 2, "a": 1}) != fingerprint({"a": 2})


def test_replay_reuse_and_no_key():
    store = IdempotencyStore("svc")
    calls = []

    def work():
        calls.append(1)
        return {"n": len(calls)}

    assert store.run(None, {}, work) == (200, {"n": 1}, False)
    assert store.run(None, {}, work) == (200, {"n": 2}, False)
    assert store.run("k1", {"x": 1}, work) == (200, {"n": 3}, False)
    assert store.run('"k1"', {"x": 1}, work) == (200, {"n": 3}, True)
    assert len(calls) == 3 and store.replayed == 1
    with pytest.raises(IdempotencyError) as err:
        store.run("k1", {"x": 2}, work)
    assert err.value.status == 422


def test_errors_are_not_stored_and_the_key_can_be_retried():
    store = IdempotencyStore("svc")

    def fails():
        raise HTTPException(409, "already resolved")

    with pytest.raises(HTTPException):
        store.run("k", {}, fails)
    assert store.run("k", {}, lambda: {"ok": True}) == (200, {"ok": True}, False)


def test_a_key_still_running_is_409():
    store = IdempotencyStore("svc")
    inside, release = threading.Event(), threading.Event()
    results = {}

    def slow():
        inside.set()
        release.wait(5)
        return {"done": True}

    worker = threading.Thread(target=lambda: results.setdefault("first", store.run("busy", {}, slow)))
    worker.start()
    inside.wait(5)
    with pytest.raises(IdempotencyError) as err:
        store.run("busy", {}, lambda: {"done": False})
    assert err.value.status == 409
    release.set()
    worker.join(5)
    assert results["first"] == (200, {"done": True}, False)
    assert store.run("busy", {}, lambda: {"done": False})[2] is True


def test_expiry_and_eviction():
    now = {"t": 0.0}
    store = IdempotencyStore("svc", ttl_s=10, clock=lambda: now["t"], max_entries=2)
    store.run("a", {}, lambda: 1)
    now["t"] = 11
    assert store.run("a", {}, lambda: 2) == (200, 2, False)
    store.run("b", {}, lambda: 3)
    store.run("c", {}, lambda: 4)
    assert list(store._memory) == ["b", "c"]


def test_redis_shares_answers_between_replicas_and_degrades_when_down():
    redis = FakeRedis()
    one, two = IdempotencyStore("svc", redis), IdempotencyStore("svc", redis)
    one.run("shared", {"q": 1}, lambda: {"plan": "A"})
    (key,) = redis.data
    assert key.startswith("idem:http:svc:") and redis.ttls[key] == 24 * 3600
    assert two.run("shared", {"q": 1}, lambda: {"plan": "B"}) == (200, {"plan": "A"}, True)
    redis.data[key] = redis.data[key].encode()  # redis-py without decode_responses returns bytes
    three = IdempotencyStore("svc", redis)
    assert three.run("shared", {"q": 1}, lambda: {"plan": "C"})[1] == {"plan": "A"}
    redis.broken = True
    four = IdempotencyStore("svc", redis)
    assert four.run("shared", {"q": 1}, lambda: {"plan": "D"}) == (200, {"plan": "D"}, False)
    assert four.run("shared", {"q": 1}, lambda: {"plan": "E"}) == (200, {"plan": "D"}, True)


def test_respond_in_an_endpoint():
    store = IdempotencyStore("svc")
    app = FastAPI()
    counter = {"n": 0}

    @app.post("/act")
    def act(body: dict, key: str | None = Header(default=None, alias="Idempotency-Key")):
        def run():
            counter["n"] += 1
            return {"n": counter["n"], "body": body}

        return respond(store, key, body, run)

    client = TestClient(app)
    first = client.post("/act", json={"a": 1}, headers={"Idempotency-Key": '"abc"'})
    again = client.post("/act", json={"a": 1}, headers={"Idempotency-Key": '"abc"'})
    assert first.json() == again.json() == {"n": 1, "body": {"a": 1}}
    assert "idempotent-replayed" not in first.headers and again.headers["idempotent-replayed"] == "true"
    assert client.post("/act", json={"a": 2}, headers={"Idempotency-Key": "abc"}).status_code == 422
    assert client.post("/act", json={"a": 2}, headers={"Idempotency-Key": '""'}).status_code == 400
    assert client.post("/act", json={"a": 2}).json()["n"] == 2
