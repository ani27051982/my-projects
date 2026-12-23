# Author: Animesh Kumar Dubey
"""BriefingStore and the wired service against MongoDB 8 in Testcontainers."""

import pytest
from notam_fakes import mongo_url
from pymongo.errors import DuplicateKeyError

from crewops.briefing.store import BriefingStore
from crewops.common.bus import MemoryBus
from crewops.common.config import Settings

pytestmark = pytest.mark.integration


def test_versions_are_unique_per_briefing(mongo_db):
    store = BriefingStore(mongo_db)
    store.ensure_indexes()
    assert mongo_db["briefings"].index_information()["briefing_version_unique"]["unique"]
    assert store.save("S1", "crew", "a", {"x": 1}, True, False)["version"] == 1
    assert store.save("S1", "crew", "b", {"x": 2}, True, True)["version"] == 2
    assert store.save("S1", "dispatcher", "c", {}, True, False)["version"] == 1
    assert store.get("S1:crew")["text"] == "b" and store.get("S1:crew", 1)["facts"] == {"x": 1}
    with pytest.raises(DuplicateKeyError):
        mongo_db["briefings"].insert_one({"briefing_id": "S1:crew", "version": 2})
    assert [b["version"] for b in store.list("S1")] == [2, 1, 1]


def test_service_wired_from_settings(mongo_db, facts):
    from crewops.briefing.app import build_service

    url = mongo_url().rstrip("/") + f"/{mongo_db.name}?authSource=admin"
    bus = MemoryBus()
    svc = build_service(Settings(mongo_url=url, llm_model="stand-in", llm_base_url=""), bus)
    saved = svc.create(facts, "crew")
    assert saved["grounded"] and mongo_db["briefings"].count_documents({}) == 1
    assert bus.messages["briefing.ready.v1"][0]["briefing_id"] == "S-20261223-AM:crew"
