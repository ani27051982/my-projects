# Author: Animesh Kumar Dubey
import json
import random

from notam_fakes import RWY, FakeRedis

from crewops.notam import standin
from crewops.notam.cache import TTL_SECONDS, NotamCache, normalise, text_hash
from crewops.notam.schema import ParsedNotam


def test_hash_ignores_layout_but_not_prompt_or_model():
    assert normalise("  a\n  b ") == "A B"
    base = text_hash(RWY, "notam-v1", "m")
    assert base == text_hash(RWY.lower().replace("\n", "   \n"), "notam-v1", "m")
    assert base != text_hash(RWY, "notam-v2", "m")
    assert base != text_hash(RWY, "notam-v1", "other")
    assert NotamCache(None, "notam-v1", "m").key(RWY) == f"notam:parsed:{base}"


def test_round_trip_with_ttl_jitter():
    redis = FakeRedis()
    cache = NotamCache(redis, "notam-v1", "m", rng=random.Random(1))
    parsed = ParsedNotam.model_validate(standin.parse(RWY))
    assert cache.get(RWY) is None and cache.misses == 1
    cache.put(RWY, parsed, "JFK")
    key = cache.key(RWY)
    stored = json.loads(redis.data[key])
    assert stored["station"] == "JFK" and stored["closure_start"] == "2026-12-23T14:00:00Z"
    assert TTL_SECONDS <= redis.ttls[key] <= TTL_SECONDS * 1.1
    assert cache.get(RWY)["runway"] == "04L/22R" and cache.hits == 1


def test_redis_down_is_only_a_miss():
    cache = NotamCache(FakeRedis(broken=True), "notam-v1", "m")
    parsed = ParsedNotam.model_validate(standin.parse(RWY))
    cache.put(RWY, parsed)
    assert cache.get(RWY) is None and cache.errors == 2
    off = NotamCache(None, "notam-v1", "m")
    off.put(RWY, parsed)
    assert off.get(RWY) is None
