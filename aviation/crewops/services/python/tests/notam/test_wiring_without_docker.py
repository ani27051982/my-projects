# Author: Animesh Kumar Dubey
"""The NOTAM and briefing services wired from settings, with in-memory stand-ins for the MongoDB and Redis clients,
so the wiring is checked on machines without Docker too (the Testcontainers tests check it on the real stores)."""

import sys
from pathlib import Path

import pytest
from notam_fakes import RWY, FakeDatabase, FakeRedis

from crewops.common.bus import MemoryBus
from crewops.common.config import Settings

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "briefing"))
from briefing_samples import NOTAMS, NOW, OPTIONS, RISK, WEATHER  # noqa: E402

from crewops.briefing.facts import FactSheet  # noqa: E402


class FakeMongoClient:
    """Records how the service builds its client and hands out one in-memory database."""

    made: list["FakeMongoClient"] = []

    def __init__(self, url, **kwargs):
        self.url, self.kwargs = url, kwargs
        self.db = FakeDatabase()
        self.default_name = None
        FakeMongoClient.made.append(self)

    def get_default_database(self, default=None):
        self.default_name = default
        return self.db


@pytest.fixture
def fake_mongo(monkeypatch):
    import pymongo

    FakeMongoClient.made = []
    monkeypatch.setattr(pymongo, "MongoClient", FakeMongoClient)
    return FakeMongoClient


def test_notam_service_wiring_creates_indexes_and_parses(fake_mongo, monkeypatch):
    import redis

    from crewops.notam.app import build_service

    redis_clients = []

    def from_url(url, **kwargs):
        redis_clients.append((url, kwargs))
        return FakeRedis()

    monkeypatch.setattr(redis.Redis, "from_url", staticmethod(from_url))
    monkeypatch.setenv("MONGO_TIMEOUT_MS", "1500")
    settings = Settings(
        mongo_url="mongodb://db.test/crewops",
        redis_url="redis://cache.test:6379/2",
        llm_model="stand-in",
        llm_base_url="",
    )
    bus = MemoryBus()
    svc = build_service(settings, bus)
    [client] = fake_mongo.made
    assert client.url == "mongodb://db.test/crewops" and client.default_name == "crewops"
    assert client.kwargs["serverSelectionTimeoutMS"] == 1500 and client.kwargs["socketTimeoutMS"] == 3000
    assert client.kwargs["tz_aware"] is True
    assert set(client.db["notams"].indexes) == {"notam_id_unique", "airport_valid_from", "status"}
    assert client.db["notams"].indexes["notam_id_unique"]["unique"] is True
    assert client.db["llm_calls"].indexes["ttl_30_days"]["expireAfterSeconds"] == 30 * 24 * 3600
    assert set(client.db["notam_review"].indexes) == {"notam_id_unique", "status_created"}
    assert redis_clients == [("redis://cache.test:6379/2", {"socket_timeout": 1})]

    assert svc.parse("A1234/26", "JFK", RWY).status == "ACCEPTED"
    assert svc.parse("A1234/26", "JFK", RWY).cached
    assert client.db["notams"].count_documents({"status": "ACCEPTED"}) == 1
    assert len(bus.messages["notam.parsed.v1"]) == 2


def test_briefing_service_wiring_creates_indexes_and_writes(fake_mongo):
    from crewops.briefing.app import build_service

    bus = MemoryBus()
    svc = build_service(Settings(mongo_url="mongodb://db.test/ops", llm_model="stand-in", llm_base_url=""), bus)
    [client] = fake_mongo.made
    assert client.kwargs == {"serverSelectionTimeoutMS": 5000, "tz_aware": True}
    assert set(client.db["briefings"].indexes) == {"briefing_version_unique", "shift_version"}
    facts = FactSheet.build("S-20261223-AM", RISK, [OPTIONS], NOTAMS, WEATHER, now=NOW)
    saved = svc.create(facts, "crew")
    assert saved["grounded"] and saved["version"] == 1
    assert client.db["briefings"].count_documents({}) == 1
    assert bus.messages["briefing.ready.v1"][0]["briefing_id"] == "S-20261223-AM:crew"
