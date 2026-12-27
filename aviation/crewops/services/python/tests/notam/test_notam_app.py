# Author: Animesh Kumar Dubey
from fastapi.testclient import TestClient
from notam_fakes import ILS_EST, RWY

from crewops.common.bus import DeliveryError, MemoryBus
from crewops.notam.app import create_app
from crewops.notam.llm import StandInLlm
from crewops.notam.service import NotamService
from crewops.notam.store import NotamRepository, ReviewQueue


def client(fake_db) -> TestClient:
    svc = NotamService(StandInLlm(), NotamRepository(fake_db), ReviewQueue(fake_db), bus=MemoryBus())
    return TestClient(create_app(svc))


def test_parse_list_get_and_review_endpoints(fake_db):
    c = client(fake_db)
    assert c.get("/health/live").json() == {"status": "UP"}
    r = c.post("/notams/parse", json={"notam_id": "A1234/26", "station": "JFK", "text": RWY})
    assert r.status_code == 200 and r.json()["status"] == "ACCEPTED"
    c.post("/notams/parse", json={"notam_id": "B2001/26", "station": "SFO", "text": ILS_EST})
    assert [n["notam_id"] for n in c.get("/notams", params={"icao": "KJFK"}).json()] == ["A1234/26"]
    assert len(c.get("/notams", params={"status": "REVIEW"}).json()) == 1
    assert c.get("/notams/A1234/26").json()["parsed"]["runway"] == "04L/22R"
    assert c.get("/notams/Z0000/26").status_code == 404
    assert [i["notam_id"] for i in c.get("/notams/review").json()] == ["B2001/26"]

    bad = c.post("/notams/B2001/26/correct", json={"reviewer": "ops", "fields": {"runway": "01L"}})
    assert bad.status_code == 422 and bad.json()["detail"]["issues"]
    ok = c.post("/notams/B2001/26/correct", json={"reviewer": "ops", "fields": {"end_estimated": False}})
    assert ok.status_code == 200 and ok.json()["status"] == "CORRECTED"
    assert c.post("/notams/B2001/26/confirm", json={"reviewer": "ops"}).status_code == 409
    assert c.post("/notams/Z0000/26/confirm", json={"reviewer": "ops"}).status_code == 404
    assert "crewops_events_total" in c.get("/metrics").text


def test_raw_notams_from_kafka_and_readiness(fake_db):
    import time

    from pymongo.errors import ConnectionFailure

    from crewops.common.resilience import CircuitOpenError
    from crewops.notam.app import build_consumers

    bus = MemoryBus()
    svc = NotamService(StandInLlm(), NotamRepository(fake_db), ReviewQueue(fake_db), bus=bus)
    seen = []

    def consume(bootstrap, group, topics, handle, stop, **options):
        seen.append((group, topics, options))
        handle("notam.raw.v1", {"notam_id": "A1234/26", "station": "JFK", "text": RWY})
        while not stop():
            time.sleep(0.01)

    assert build_consumers(svc, {}) == []
    runners = build_consumers(svc, {"KAFKA_BOOTSTRAP": "k:9092"}, consume)
    with TestClient(create_app(svc, consumers=runners)) as c:
        deadline = time.monotonic() + 10
        while not bus.messages["notam.parsed.v1"] and time.monotonic() < deadline:
            time.sleep(0.01)
        assert c.get("/health/ready").status_code == 200
    group, topics, options = seen[0]
    assert (group, topics) == ("notam-service", ["notam.raw.v1"])
    assert set(options["retry_on"]) == {CircuitOpenError, ConnectionFailure}
    assert bus.messages["notam.parsed.v1"][0]["notam_id"] == "A1234/26"
    assert TestClient(create_app(svc, consumers=runners)).get("/health/ready").status_code == 503  # not started


def test_review_by_a_notam_id_in_the_body(fake_db):
    """The gateway refuses the id's encoded slash in a path, so the console sends the id in the body."""
    c = client(fake_db)
    parse = {"notam_id": "B2001/26", "station": "SFO", "text": ILS_EST}
    c.post("/notams/parse", json=parse)
    ok = c.post("/notams/review/confirm", json={"notam_id": "B2001/26", "reviewer": "ops"})
    assert ok.status_code == 200 and ok.json()["status"] == "CONFIRMED"
    c.post("/notams/parse", json=parse | {"notam_id": "B2002/26", "text": ILS_EST.replace("B2001", "B2002")})
    body = {"notam_id": "B2002/26", "reviewer": "ops", "fields": {"end_estimated": False}}
    fixed = c.post("/notams/review/correct", json=body)
    assert fixed.status_code == 200 and fixed.json()["status"] == "CORRECTED"
    assert c.post("/notams/review/confirm", json={"notam_id": "Z0000/26", "reviewer": "ops"}).status_code == 404
    assert c.post("/notams/review/confirm", json={"reviewer": "ops"}).status_code == 422, "no id"
    assert c.post("/notams/review/confirm", json={"notam_id": "B2001/26"}).status_code == 422, "no reviewer"


def test_the_same_key_covers_both_addresses_of_one_action(fake_db):
    c = client(fake_db)
    c.post("/notams/parse", json={"notam_id": "B2001/26", "station": "SFO", "text": ILS_EST})
    key = {"Idempotency-Key": "k-1"}
    first = c.post("/notams/review/confirm", json={"notam_id": "B2001/26", "reviewer": "ops"}, headers=key)
    again = c.post("/notams/B2001/26/confirm", json={"reviewer": "ops"}, headers=key)
    assert first.status_code == 200 and again.json() == first.json() and again.headers["idempotent-replayed"]


def test_an_undelivered_decision_is_a_503(fake_db):
    c = client(fake_db)
    c.post("/notams/parse", json={"notam_id": "B2001/26", "station": "SFO", "text": ILS_EST})

    class Down:
        def publish(self, *args):
            raise DeliveryError("broker away")

    c.app.state.service.bus = Down()
    r = c.post("/notams/review/confirm", json={"notam_id": "B2001/26", "reviewer": "ops"})
    assert r.status_code == 503 and r.headers["retry-after"] == "5"
    assert len(c.get("/notams/review").json()) == 1
