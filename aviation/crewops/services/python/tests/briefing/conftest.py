# Author: Animesh Kumar Dubey
from __future__ import annotations

import sys
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "notam"))
from briefing_samples import NOTAMS, NOW, OPTIONS, RISK, WEATHER  # noqa: E402
from notam_fakes import FakeDatabase, docker_ok, mongo_url  # noqa: E402

from crewops.briefing.facts import FactSheet  # noqa: E402


@pytest.fixture
def facts() -> FactSheet:
    return FactSheet.build("S-20261223-AM", RISK, [OPTIONS], NOTAMS, WEATHER, now=NOW)


@pytest.fixture
def fake_db() -> FakeDatabase:
    return FakeDatabase()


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
