# Author: Animesh Kumar Dubey
from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from notam_fakes import FakeDatabase, FakeRedis, docker_ok, mongo_url, redis_url


@pytest.fixture
def fake_db() -> FakeDatabase:
    return FakeDatabase()


@pytest.fixture
def fake_redis() -> FakeRedis:
    return FakeRedis()


@pytest.fixture
def mongo_db() -> Iterator:
    if not docker_ok():
        pytest.skip("Docker is not available")
    from pymongo import MongoClient

    client: MongoClient = MongoClient(mongo_url(), tz_aware=True)
    name = f"t_{uuid.uuid4().hex[:10]}"
    yield client[name]
    client.drop_database(name)
    client.close()


@pytest.fixture
def real_redis() -> Iterator:
    if not docker_ok():
        pytest.skip("Docker is not available")
    import redis

    client = redis.Redis.from_url(redis_url())
    client.flushdb()
    yield client
    client.close()
