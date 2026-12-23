# Author: Animesh Kumar Dubey
"""notam-service HTTP: Idempotency-Key on confirm and correct, 503 while MongoDB is down, shedding rules."""

from fastapi.testclient import TestClient
from notam_fakes import ILS_EST, RWY, FakeRedis
from pymongo.errors import ServerSelectionTimeoutError

from crewops.common.bus import MemoryBus
from crewops.common.http_guards import LoadShedder
from crewops.common.resilience import BreakerState
from crewops.notam.app import SHED_RULES, create_app
from crewops.notam.cache import NotamCache
from crewops.notam.llm import StandInLlm
from crewops.notam.service import NotamService
from crewops.notam.store import NotamRepository, ReviewQueue, guard_stores


def service(db, redis=None, guard=False):
    repo, review = NotamRepository(db), ReviewQueue(db)
    if guard:
        repo, review = guard_stores(repo, review, failure_threshold=2, reset_timeout=60)
    backend = StandInLlm()
    cache = NotamCache(redis, "notam-v1", backend.model_id) if redis is not None else None
    return NotamService(backend, repo, review, bus=MemoryBus(), cache=cache)


def test_confirm_and_correct_accept_an_idempotency_key(fake_db):
    redis = FakeRedis()
    svc = service(fake_db, redis)
    client = TestClient(create_app(svc))
    client.post("/notams/parse", json={"notam_id": "B2001/26", "station": "KSFO", "text": ILS_EST})
    key = {"Idempotency-Key": '"review-1"'}
    body = {"reviewer": "ops", "fields": {"end_estimated": False}}
    first = client.post("/notams/B2001/26/correct", json=body, headers=key)
    assert first.status_code == 200 and first.json()["status"] == "CORRECTED"
    again = client.post("/notams/B2001/26/correct", json=body, headers=key)
    assert again.status_code == 200 and again.json() == first.json() and again.headers["idempotent-replayed"]
    assert len(svc.bus.messages["notam.parsed.v1"]) == 1, "the replay published nothing"
    assert client.post("/notams/B2001/26/correct", json=body).status_code == 409  # without a key: already done
    other = client.post("/notams/B2001/26/confirm", json={"reviewer": "ops"}, headers=key)
    assert other.status_code == 422, "the same key for another action is refused"
    assert any(k.startswith("idem:http:notam-service:") for k in redis.data)

    client.post("/notams/parse", json={"notam_id": "B2001/26", "station": "KSFO", "text": ILS_EST})
    confirm_key = {"Idempotency-Key": "confirm-2"}
    missing = client.post("/notams/Z9/26/confirm", json={"reviewer": "ops"}, headers=confirm_key)
    assert missing.status_code == 404
    assert client.post("/notams/Z9/26/confirm", json={"reviewer": "ops"}, headers=confirm_key).status_code == 404


class DownCollection:
    def __getattr__(self, name):
        def fail(*args, **kwargs):
            raise ServerSelectionTimeoutError("mongo:27017: timed out")

        return fail


class DownDb:
    def __getitem__(self, name):
        return DownCollection()


def test_mongo_down_answers_503_fast_and_the_breaker_shows_it():
    svc = service(DownDb(), guard=True)
    client = TestClient(create_app(svc))
    body = {"notam_id": "A1234/26", "station": "KJFK", "text": RWY}
    for _ in range(2):  # connection failures: 503 with the default Retry-After
        r = client.post("/notams/parse", json=body)
        assert r.status_code == 503 and r.headers["retry-after"] == "5"
    opened = client.post("/notams/parse", json=body)
    assert opened.status_code == 503 and "circuit mongo-notam is open" in opened.json()["detail"]
    assert 1 <= int(opened.headers["retry-after"]) <= 60
    assert client.get("/notams").status_code == 503
    assert svc.repo.breaker.state is BreakerState.OPEN and svc.repo.breaker is svc.review.breaker
    report = client.get("/health/breakers").json()
    assert report["status"] == "DEGRADED" and "mongo-notam" in [b["name"] for b in report["breakers"]]
    assert (
        svc.metrics.registry.get_sample_value(
            "crewops_events_total", {"service": "notam-service", "topic": "notam.store", "outcome": "unavailable"}
        )
        == 4
    )


def test_guarded_stores_pass_through_when_mongo_is_up(fake_db):
    svc = service(fake_db, guard=True)
    client = TestClient(create_app(svc))
    assert (
        client.post("/notams/parse", json={"notam_id": "A1234/26", "station": "KJFK", "text": RWY}).json()["status"]
        == "ACCEPTED"
    )
    assert svc.repo.breaker.state is BreakerState.CLOSED


def test_confirm_and_correct_are_never_shed(fake_db, monkeypatch):
    monkeypatch.setenv("SHED_MAX_CONCURRENCY", "2")
    app = create_app(service(fake_db))
    shedder: LoadShedder = app.state.shedder
    client = TestClient(app)
    client.post("/notams/parse", json={"notam_id": "B2001/26", "station": "KSFO", "text": ILS_EST})
    shedder.in_flight = 2
    assert client.get("/notams/review").status_code == 503
    assert client.post("/notams/parse", json={"notam_id": "C1/26", "station": "KSFO", "text": RWY}).status_code == 503
    assert client.post("/notams/B2001/26/confirm", json={"reviewer": "ops"}).status_code == 200
    assert SHED_RULES.classify("POST", "/notams/B2001/26/correct").name == "CRITICAL"
    monkeypatch.delenv("SHED_MAX_CONCURRENCY")
    assert create_app(service(fake_db)).state.shedder is None
