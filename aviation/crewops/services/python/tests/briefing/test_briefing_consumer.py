# Author: Animesh Kumar Dubey
"""briefing-service's consumer: facts from the bus, one briefing per shift after a burst, the wiring and readiness."""

from __future__ import annotations

import time
from datetime import UTC, datetime

import pytest
from briefing_samples import NOTAMS, NOW, OPTIONS, RISK, WEATHER
from fastapi.testclient import TestClient

from crewops.briefing import app as ba
from crewops.briefing.service import BriefingService
from crewops.briefing.store import BriefingStore
from crewops.briefing.writer import BriefingWriter
from crewops.common import contracts
from crewops.common.bus import MemoryBus
from crewops.notam.llm import StandInLlm


def _wait(check, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not check() and time.monotonic() < deadline:
        time.sleep(0.01)
    return check()


def _service(fake_db):
    bus = MemoryBus()
    return BriefingService(BriefingWriter(StandInLlm()), BriefingStore(fake_db), bus=bus), bus


@pytest.mark.parametrize(
    ("at", "shift"),
    [
        (datetime(2026, 12, 23, 6, 0, tzinfo=UTC), "ops-20261223-AM"),
        (datetime(2026, 12, 23, 13, 59, tzinfo=UTC), "ops-20261223-AM"),
        (datetime(2026, 12, 23, 14, 0, tzinfo=UTC), "ops-20261223-PM"),
        (datetime(2026, 12, 23, 22, 30, tzinfo=UTC), "ops-20261223-NT"),
        (datetime(2026, 12, 24, 3, 0, tzinfo=UTC), "ops-20261223-NT"),
        (datetime(2026, 12, 23, 15, 0), "ops-20261223-PM"),
    ],
)
def test_shift_bands(at, shift):
    assert ba.shift_of(at) == shift


def test_a_burst_of_facts_gives_one_briefing_for_the_shift(fake_db):
    service, bus = _service(fake_db)
    consumer = ba.BriefingConsumer(service, ba.FactCollector(clock=lambda: NOW), quiet_s=60, max_wait_s=600)
    consumer.collector.handle("wx.observation.v1", WEATHER[0])
    assert consumer.debouncer.pending == 0  # weather only updates the facts
    consumer.handle("risk.items.v1", RISK)
    consumer.handle("recovery.options.v1", OPTIONS)
    for notam in NOTAMS:
        consumer.handle("notam.parsed.v1", notam)
    assert consumer.debouncer.flush() == []
    [saved] = consumer.debouncer.flush(force=True)
    assert saved["shift_id"] == "ops-20261223-AM" and saved["version"] == 1 and "CR0042" in saved["text"]
    [event] = bus.messages["briefing.ready.v1"]
    contracts.validate("briefing.ready.v1", event)
    assert event["shift_id"] == "ops-20261223-AM"
    assert consumer.last == {"shift_id": "ops-20261223-AM", "briefing_id": saved["briefing_id"], "version": 1}
    with pytest.raises(ValueError, match="does not start a briefing"):
        consumer.handle("roster.changed.v1", {})


def test_consumer_wiring_readiness_and_state(fake_db):
    service, bus = _service(fake_db)
    seen = []

    def consume(bootstrap, group, topics, handle, stop, **options):
        seen.append((group, topics, options))
        if topics[-1] == "wx.observation.v1":
            for topic, event in (("risk.items.v1", RISK), ("wx.observation.v1", WEATHER[0])):
                handle(topic, event)
        else:
            assert _wait(lambda: consumer.collector.weather)
            handle("notam.parsed.v1", NOTAMS[0])  # the risk run went to another replica
        while not stop():
            time.sleep(0.01)

    consumer, runners = ba.build_consumer(
        service, {"KAFKA_BOOTSTRAP": "k:9092", "BRIEFING_DEBOUNCE_S": "0.05", "BRIEFING_SHIFT_PREFIX": "e2e"}, consume
    )
    with TestClient(ba.create_app(service, consumer=consumer, consumers=runners)) as client:
        deadline = time.monotonic() + 10
        while not bus.messages["briefing.ready.v1"] and time.monotonic() < deadline:
            time.sleep(0.02)
        assert client.get("/health/ready").status_code == 200
        state = client.get("/briefings/consumer").json()
        assert state["last"]["shift_id"].startswith("e2e-") and state["current_shift"].startswith("e2e-")
        shift = state["last"]["shift_id"]
        assert client.get("/briefings", params={"shift_id": shift}).json()[0]["version"] == 1
        text = client.get(f"/briefings/{shift}:dispatcher").json()["text"]
        assert "CR0042" in text and "A1234/26" in text, "a replica that starts again still knows the risk run"
    (facts, triggers) = sorted(seen, key=lambda s: len(s[1]), reverse=True)
    assert facts[0].startswith("briefing-service-") and facts[2] == {"commit": False}
    assert facts[1] == ["risk.items.v1", "recovery.options.v1", "notam.parsed.v1", "wx.observation.v1"]
    assert triggers == ("briefing-service", ["risk.items.v1", "recovery.options.v1", "notam.parsed.v1"], {})
    _, none = ba.build_consumer(service, {})
    assert none == []
    assert TestClient(ba.create_app(service)).get("/briefings/consumer").status_code == 404
