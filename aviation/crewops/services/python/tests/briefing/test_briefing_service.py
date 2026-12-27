# Author: Animesh Kumar Dubey
from datetime import UTC, datetime

import pytest
from briefing_samples import NOTAMS, NOW, OPTIONS, RISK, WEATHER
from fastapi.testclient import TestClient

from crewops.briefing.app import create_app
from crewops.briefing.facts import FactSheet
from crewops.briefing.service import BriefingService, FactCollector
from crewops.briefing.store import BriefingStore, briefing_id
from crewops.briefing.writer import BriefingWriter
from crewops.common import contracts
from crewops.common.bus import MemoryBus
from crewops.notam.llm import LlmError, StandInLlm


class Scripted:
    """A backend that replies with the given drafts in order (an exception is raised, not returned)."""

    model_id = "scripted"

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = 0

    def complete(self, messages, json_schema=None):
        self.calls += 1
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def make(fake_db, backend):
    bus = MemoryBus()
    return BriefingService(BriefingWriter(backend), BriefingStore(fake_db), bus=bus), bus


def test_stand_in_briefing_is_grounded_saved_and_published(fake_db, facts):
    svc, bus = make(fake_db, StandInLlm())
    saved = svc.create(facts, "dispatcher")
    assert saved["version"] == 1 and saved["grounded"] and not saved["template_fallback"]
    assert saved["briefing_id"] == briefing_id("S-20261223-AM", "dispatcher")
    [event] = bus.messages["briefing.ready.v1"]
    contracts.validate("briefing.ready.v1", event)
    assert event["version"] == 1 and event["grounded"] is True
    assert svc.create(facts, "dispatcher")["version"] == 2


def test_invented_number_is_regenerated_once(fake_db, facts):
    backend = Scripted("Crew CR0042 risk 99%.", "Crew CR0042 risk 42% on P-1001.")
    svc, _ = make(fake_db, backend)
    saved = svc.create(facts, "crew")
    assert saved["text"] == "Crew CR0042 risk 42% on P-1001."
    assert not saved["template_fallback"] and saved["attempts"] == 2 and saved["ungrounded"] == ["99%"]


def test_two_bad_drafts_fall_back_to_the_template(fake_db, facts):
    backend = Scripted("Divert to LAX.", LlmError("timeout"))
    svc, bus = make(fake_db, backend)
    saved = svc.create(facts)
    assert saved["template_fallback"] and saved["grounded"]
    assert saved["text"].startswith("Shift S-20261223-AM briefing for dispatcher")
    assert saved["ungrounded"] == ["LAX", "llm: timeout"]
    assert bus.messages["briefing.ready.v1"][0]["template_fallback"] is True


def test_writer_checks_audience_and_prompt(facts):
    with pytest.raises(ValueError):
        BriefingWriter(StandInLlm()).draft(facts, "pilots")
    with pytest.raises(KeyError):
        BriefingWriter(StandInLlm(), "briefing-v9")


def test_collector_keeps_latest_inputs():
    bus, collector = MemoryBus(), FactCollector(max_notams=1, clock=lambda: NOW)
    collector.subscribe(bus)
    bus.publish("risk.items.v1", "r1", RISK)
    bus.publish("recovery.options.v1", "s1", OPTIONS)
    for n in NOTAMS:
        bus.publish("notam.parsed.v1", n["notam_id"], n)
    for w in WEATHER:
        bus.publish("wx.observation.v1", w["station"], w)
    collector.handle("something.else", {})
    sheet = collector.facts("S1")
    assert [n.notam_id for n in sheet.notams] == ["C3001/26"]  # only the one that ends last is kept
    assert len(sheet.risks) == 2 and len(sheet.weather) == 2


def test_store_versions_and_retries_on_a_taken_number(fake_db):
    store = BriefingStore(fake_db, max_tries=2)
    store.ensure_indexes()
    first = store.save("S1", "crew", "t1", {}, True, False)
    assert store.get("S1:crew")["version"] == 1 and store.get("S1:crew", 1)["text"] == "t1"
    assert store.get("S1:crew", 9) is None
    real = store.latest_version
    store.latest_version = lambda bid: 0  # simulate a writer that read a stale latest version
    with pytest.raises(RuntimeError):
        store.save("S1", "crew", "t2", {}, True, False)
    store.latest_version = real
    assert store.save("S1", "crew", "t2", {}, True, False)["version"] == 2
    assert [b["version"] for b in store.list("S1")] == [2, 1] and "facts" not in store.list("S1")[0]
    assert first["created_at"].endswith("+00:00")


def test_api(fake_db, facts):
    svc, _ = make(fake_db, StandInLlm())
    collector = FactCollector()
    collector.handle("risk.items.v1", RISK)
    c = TestClient(create_app(svc, collector))
    r = c.post("/briefings", json={"shift_id": "S2", "audience": "crew"})
    assert r.status_code == 200 and "CR0042" in r.json()["text"]
    r = c.post("/briefings", json={"shift_id": "S-20261223-AM", "facts": facts.model_dump(mode="json")})
    assert r.json()["briefing_id"] == "S-20261223-AM:dispatcher"
    assert c.post("/briefings", json={"shift_id": "other", "facts": facts.model_dump(mode="json")}).status_code == 422
    assert c.post("/briefings", json={"shift_id": "S2", "audience": "pilots"}).status_code == 422
    assert c.get("/briefings/S2:crew").json()["version"] == 1
    assert c.get("/briefings/S2:crew", params={"version": 3}).status_code == 404
    assert len(c.get("/briefings", params={"shift_id": "S2"}).json()) == 1


def test_without_a_bus_the_briefing_is_saved_but_not_announced(fake_db, facts):
    svc = BriefingService(BriefingWriter(StandInLlm()), BriefingStore(fake_db))
    saved = svc.create(facts, "crew")
    assert saved["version"] == 1 and saved["grounded"]
    assert svc.store.get(saved["briefing_id"])["text"] == saved["text"]


def test_store_reads_documents_written_without_a_timestamp_or_with_a_naive_one(fake_db):
    from datetime import datetime

    store = BriefingStore(fake_db)
    fake_db["briefings"].insert_one({"briefing_id": "S9:crew", "shift_id": "S9", "version": 1, "text": "old"})
    fake_db["briefings"].insert_one(
        {
            "briefing_id": "S9:crew",
            "shift_id": "S9",
            "version": 2,
            "text": "naive",
            "created_at": datetime(2026, 12, 23, 6, 0),
        }
    )
    old = store.get("S9:crew", 1)
    assert old == {"briefing_id": "S9:crew", "shift_id": "S9", "version": 1, "text": "old"}
    assert store.get("S9:crew")["created_at"] == "2026-12-23T06:00:00+00:00"


def test_facts_follow_the_event_time_and_drop_what_is_over():
    wall = {"now": datetime(2026, 12, 27, 9, 0, tzinfo=UTC)}
    collector = FactCollector(clock=lambda: wall["now"])
    assert collector.now() == wall["now"], "nothing seen yet: the wall clock"
    collector.handle("wx.observation.v1", WEATHER[0])
    assert collector.now() == datetime(2026, 12, 23, 13, 51, tzinfo=UTC)
    collector.handle("risk.items.v1", RISK | {"occurred_at": "2026-12-23T21:00:00+00:00"})
    collector.handle("risk.items.v1", RISK | {"occurred_at": "2026-12-23T18:00:00+00:00", "items": []})  # late
    collector.handle("wx.observation.v1", WEATHER[0] | {"observed_at": "2026-12-23T09:51:00Z", "wind_kt": 1})  # late
    for n in NOTAMS:
        collector.handle("notam.parsed.v1", n)
    sheet = collector.facts("S1")
    assert sheet.generated_at == datetime(2026, 12, 23, 21, 0, tzinfo=UTC) and len(sheet.risks) == 2
    assert [n.notam_id for n in sheet.notams] == ["C3001/26"], "A1234/26 ended at 20:00Z"
    assert sheet.weather[0].wind_kt == 22


def test_plans_stay_for_a_shift_and_a_new_answer_replaces_the_old_one():
    wall = {"now": datetime(2026, 12, 27, 9, 0, tzinfo=UTC)}
    collector = FactCollector(clock=lambda: wall["now"])
    collector.handle("recovery.options.v1", OPTIONS | {"scenario_id": "old", "occurred_at": "2026-12-27T00:30:00Z"})
    collector.handle("recovery.options.v1", OPTIONS | {"occurred_at": "2026-12-27T08:00:00Z"})
    collector.handle("recovery.options.v1", OPTIONS | {"occurred_at": "2026-12-27T08:30:00Z", "options": []})
    assert [(p.scenario_id, p.options) for p in collector.facts("S1").plans] == [("s1", [])]
    wall["now"] = datetime(2026, 12, 27, 17, 0, tzinfo=UTC)
    assert collector.facts("S1").plans == []


def test_the_model_is_not_asked_before_the_first_risk_run(fake_db):
    class Claims:
        model_id = "claims"

        def complete(self, messages, json_schema=None):
            return "No crew is at risk."

    svc, _ = make(fake_db, Claims())
    saved = svc.create(FactSheet.build("S1"))
    assert "No risk run seen yet" in saved["text"] and saved["template_fallback"]
