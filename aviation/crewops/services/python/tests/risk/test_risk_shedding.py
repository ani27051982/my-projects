# Author: Animesh Kumar Dubey
"""risk-engine HTTP: under overload the board reads are shed first, runs at the limit."""

from fastapi.testclient import TestClient

from crewops.common.bus import MemoryBus
from crewops.common.http_guards import LoadShedder
from crewops.risk.publisher import RiskPublisher
from crewops.risk.service import DEFAULT_MAX_CONCURRENCY, create_app


def test_board_reads_shed_before_runs(engine, fake_redis):
    shedder = LoadShedder("risk-engine", max_concurrent=4, low_share=0.5)
    client = TestClient(create_app(engine, RiskPublisher(MemoryBus(), fake_redis), shedder=shedder))
    shedder.in_flight = 2
    board = client.get("/board/latest")
    assert board.status_code == 503 and board.headers["retry-after"] == "1" and board.json()["priority"] == "LOW"
    run = client.post("/runs", json={"run_id": "x"})
    assert run.status_code == 422, "a run is NORMAL: it gets in (and fails validation) below the limit"
    shedder.in_flight = 4
    assert client.post("/runs", json={"run_id": "x"}).status_code == 503
    assert client.get("/health/live").status_code == 200
    shedder.in_flight = 0
    assert client.get("/board/latest").status_code == 404


def test_default_limit(engine, fake_redis, monkeypatch):
    monkeypatch.delenv("SHED_MAX_CONCURRENCY", raising=False)
    app = create_app(engine, RiskPublisher(MemoryBus(), fake_redis))
    assert app.state.shedder.max_concurrent == DEFAULT_MAX_CONCURRENCY
