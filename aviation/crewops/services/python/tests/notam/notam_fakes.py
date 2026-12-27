"""A very small in-memory stand-in for the pymongo calls the stores make (no mongomock needed).

Integration tests run the same stores against a real MongoDB 8 in Testcontainers.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import copy
import itertools
from types import SimpleNamespace
from typing import Any

from pymongo.errors import DuplicateKeyError

_ids = itertools.count(1)


class FakeCursor:
    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self.docs = docs

    def sort(self, key: str, direction: int = 1) -> FakeCursor:
        self.docs.sort(key=lambda d: (d.get(key) is None, d.get(key)), reverse=direction < 0)
        return self

    def limit(self, n: int) -> FakeCursor:
        self.docs = self.docs[:n] if n else self.docs
        return self

    def __iter__(self):  # type: ignore[no-untyped-def]
        return iter(self.docs)


class FakeCollection:
    def __init__(self) -> None:
        self.docs: list[dict[str, Any]] = []
        self.indexes: dict[str, dict[str, Any]] = {}

    def create_index(self, keys: list[tuple[str, int]], **kwargs: Any) -> str:
        name = kwargs.get("name") or "_".join(k for k, _ in keys)
        self.indexes[name] = {"keys": [k for k, _ in keys], **kwargs}
        return name

    def _match(self, doc: dict[str, Any], query: dict[str, Any]) -> bool:
        def hit(value: Any, wanted: Any) -> bool:
            if isinstance(wanted, dict) and "$not" in wanted:  # only {"$not": {"$gt": x}}
                return value is None or not value > wanted["$not"]["$gt"]
            return value == wanted

        return all(hit(doc.get(k), v) for k, v in query.items())

    def _check_unique(self, doc: dict[str, Any], skip: dict[str, Any] | None = None) -> None:
        for index in self.indexes.values():
            if index.get("unique"):
                key = tuple(doc.get(k) for k in index["keys"])
                for other in self.docs:
                    if other is not skip and tuple(other.get(k) for k in index["keys"]) == key:
                        raise DuplicateKeyError(f"duplicate key {key}")

    def insert_one(self, doc: dict[str, Any]) -> None:
        self._check_unique(doc)
        doc.setdefault("_id", next(_ids))
        self.docs.append(copy.deepcopy(doc))

    def update_one(self, query: dict[str, Any], update: dict[str, Any], upsert: bool = False) -> SimpleNamespace:
        for doc in self.docs:
            if self._match(doc, query):
                doc.update(copy.deepcopy(update.get("$set", {})))
                return SimpleNamespace(matched_count=1)
        if upsert:
            new = {**query, **update.get("$setOnInsert", {}), **update.get("$set", {})}
            self.insert_one(new)
        return SimpleNamespace(matched_count=0)

    def find_one(
        self, query: dict[str, Any], projection: dict[str, int] | None = None, sort: list[tuple[str, int]] | None = None
    ) -> dict[str, Any] | None:
        docs = list(self.find(query, projection))
        if sort:
            key, direction = sort[0]
            docs = list(FakeCursor(docs).sort(key, direction))
        return docs[0] if docs else None

    def find(self, query: dict[str, Any] | None = None, projection: dict[str, int] | None = None) -> FakeCursor:
        out = []
        for doc in self.docs:
            if self._match(doc, query or {}):
                item = copy.deepcopy(doc)
                for field, keep in (projection or {}).items():
                    if not keep:
                        item.pop(field, None)
                out.append(item)
        return FakeCursor(out)

    def count_documents(self, query: dict[str, Any]) -> int:
        return len(list(self.find(query)))


class FakeDatabase:
    def __init__(self) -> None:
        self.collections: dict[str, FakeCollection] = {}

    def __getitem__(self, name: str) -> FakeCollection:
        return self.collections.setdefault(name, FakeCollection())


class FakeRedis:
    def __init__(self, broken: bool = False) -> None:
        self.data: dict[str, str] = {}
        self.ttls: dict[str, int | None] = {}
        self.broken = broken

    def get(self, name: str) -> str | None:
        if self.broken:
            raise ConnectionError("redis is down")
        return self.data.get(name)

    def set(self, name: str, value: str, ex: int | None = None) -> bool:
        if self.broken:
            raise ConnectionError("redis is down")
        self.data[name] = value
        self.ttls[name] = ex
        return True


# Testcontainers, started once per test session and shared by every directory that asks ---------------
_containers: dict[str, Any] = {}


def docker_ok() -> bool:
    try:
        import docker

        docker.from_env().ping()
        return True
    except Exception:  # noqa: BLE001 - no Docker means the integration tests are skipped
        return False


def mongo_url() -> str:
    if "mongo" not in _containers:
        import atexit
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            from testcontainers.mongodb import MongoDbContainer

        container = MongoDbContainer("mongo:8")
        container.start()
        atexit.register(container.stop)
        _containers["mongo"] = container
    return _containers["mongo"].get_connection_url()


def redis_url() -> str:
    if "redis" not in _containers:
        import atexit
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            from testcontainers.redis import RedisContainer

        container = RedisContainer("redis:7-alpine")
        container.start()
        atexit.register(container.stop)
        _containers["redis"] = container
    c = _containers["redis"]
    return f"redis://{c.get_container_host_ip()}:{c.get_exposed_port(6379)}/0"


# Sample NOTAMs ---------------------------------------------------------------------------------------
RWY = """A1234/26 NOTAMN
Q) KZNY/QMRLC/IV/NBO/A/000/999/4038N07347W005
A) KJFK B) 2612231400 C) 2612232000
E) RWY 22R/04L CLSD DUE TO MAINT"""

ILS_EST = """B2001/26 NOTAMN
Q) KZOA/QICAS/IV/BO/A/000/999/3737N12223W005
A) KSFO B) 2612240230 C) 2612250230 EST
E) ILS RWY 28R GP U/S"""

TWY = """C3001/26 NOTAMN
Q) KZBW/QMXLC/IV/M/A/000/999/4222N07100W005
A) KBOS B) 2612240645 C) 2612260645
E) TWY S CLSD BTN TWY Y AND TWY Z"""
