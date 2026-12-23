# Author: Animesh Kumar Dubey
from fastapi.testclient import TestClient
from notam_fakes import ILS_EST, RWY

from crewops.common.bus import MemoryBus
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
