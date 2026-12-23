# Author: Animesh Kumar Dubey
"""The in-memory bus: envelopes, contract checks and synchronous delivery."""

import pytest

from crewops.common.bus import MemoryBus, bus_from_env, envelope


def test_memory_bus_checks_contracts_by_default_and_can_skip_them():
    strict = MemoryBus()
    with pytest.raises(Exception, match="required"):
        strict.publish("delay.forecast.v1", "k", {"nothing": "useful"})
    assert strict.messages["delay.forecast.v1"] == []
    loose = MemoryBus(validate=False)
    got = []
    loose.subscribe("delay.forecast.v1", got.append)
    event = loose.publish("delay.forecast.v1", "k", {"nothing": "useful"})
    assert event["nothing"] == "useful" and "event_id" in event and "occurred_at" in event
    assert loose.messages["delay.forecast.v1"] == [event] and got == [event]


def test_envelope_keeps_given_ids_and_bus_from_env_without_kafka(monkeypatch):
    kept = envelope({"event_id": "e-1", "x": 1})
    assert kept["event_id"] == "e-1" and kept["x"] == 1
    monkeypatch.delenv("KAFKA_BOOTSTRAP", raising=False)
    assert isinstance(bus_from_env(), MemoryBus)
