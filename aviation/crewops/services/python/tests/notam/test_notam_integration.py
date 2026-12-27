# Author: Animesh Kumar Dubey
"""MongoDB 8 and Redis 7 in Testcontainers: the real stores, indexes, TTLs and the wired service."""

import pytest
from notam_fakes import ILS_EST, RWY, mongo_url, redis_url

from crewops.common.bus import MemoryBus
from crewops.common.config import Settings
from crewops.notam import standin
from crewops.notam.cache import TTL_SECONDS, NotamCache
from crewops.notam.schema import ParsedNotam
from crewops.notam.store import NotamRepository, ReviewQueue

pytestmark = pytest.mark.integration


def test_repository_and_review_queue_on_mongo(mongo_db):
    repo, review = NotamRepository(mongo_db), ReviewQueue(mongo_db)
    repo.ensure_indexes()
    review.ensure_indexes()
    info = mongo_db["notams"].index_information()
    assert info["notam_id_unique"]["unique"] and "airport_valid_from" in info and "status" in info
    assert mongo_db["llm_calls"].index_information()["ttl_30_days"]["expireAfterSeconds"] == 30 * 24 * 3600
    assert mongo_db["notam_review"].index_information()["notam_id_unique"]["unique"]

    doc = ParsedNotam.model_validate(standin.parse(RWY)).to_doc()
    repo.save("A1234/26", "JFK", RWY, "ACCEPTED", doc, [])
    repo.save("A1234/26", "JFK", RWY, "ACCEPTED", doc, [])  # upsert, still one document
    assert mongo_db["notams"].count_documents({}) == 1
    assert repo.get("A1234/26")["parsed"]["runway"] == "04L/22R"
    assert repo.list(icao="KJFK", status="ACCEPTED")[0]["notam_id"] == "A1234/26"
    assert repo.get("nope") is None
    repo.log_call("notam-v1", "m", True, 0.12)
    assert mongo_db["llm_calls"].count_documents({}) == 1

    review.enqueue("B2001/26", "SFO", ILS_EST, None, ["confidence 0.70 is under 0.80"])
    assert review.list()[0]["reasons"]
    assert review.claim("B2001/26") and not review.claim("B2001/26")
    review.release("B2001/26")
    assert review.claim("B2001/26")
    review.resolve("B2001/26", "ops", "correct", {"x": 1})
    assert not review.claim("B2001/26")
    assert review.list() == [] and review.list("RESOLVED")[0]["resolution"]["by"] == "ops"


def test_cache_on_redis_sets_a_jittered_ttl(real_redis):
    cache = NotamCache(real_redis, "notam-v1", "stand-in-rules")
    cache.put(RWY, ParsedNotam.model_validate(standin.parse(RWY)), "JFK")
    ttl = real_redis.ttl(cache.key(RWY))
    assert TTL_SECONDS - 5 <= ttl <= TTL_SECONDS * 1.1
    assert cache.get(RWY)["airport"] == "KJFK"


def test_service_wired_from_settings(mongo_db, real_redis):
    from crewops.notam.app import build_service

    url = mongo_url().rstrip("/") + f"/{mongo_db.name}?authSource=admin"
    settings = Settings(mongo_url=url, redis_url=redis_url(), llm_model="stand-in", llm_base_url="")
    bus = MemoryBus()
    svc = build_service(settings, bus)
    assert svc.parse("A1234/26", "JFK", RWY).status == "ACCEPTED"
    again = svc.parse("A1234/26", "JFK", RWY)
    assert again.cached
    assert mongo_db["notams"].count_documents({"status": "ACCEPTED"}) == 1
    assert len(bus.messages["notam.parsed.v1"]) == 2
