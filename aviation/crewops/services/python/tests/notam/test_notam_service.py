# Author: Animesh Kumar Dubey
from datetime import timedelta

import pytest
from notam_fakes import ILS_EST, RWY, FakeRedis

from crewops.common import contracts
from crewops.common.bus import DeliveryError, MemoryBus
from crewops.common.config import Settings
from crewops.notam import standin, store
from crewops.notam.cache import NotamCache
from crewops.notam.llm import LlmError, StandInLlm
from crewops.notam.service import NotamService, ReviewError
from crewops.notam.store import NotamRepository, ReviewQueue


class Broken:
    model_id = "broken"

    def complete(self, messages, json_schema=None):
        raise LlmError("timeout")


class Fixed:
    """Returns one canned answer, whatever the text."""

    model_id = "fixed"

    def __init__(self, answer):
        self.answer = answer

    def complete(self, messages, json_schema=None):
        import json

        return json.dumps(self.answer)


def make(fake_db, backend=None, redis=None):
    backend = backend or StandInLlm()
    bus = MemoryBus()
    settings = Settings(prompt_version="notam-v1", confidence_min=0.8)
    cache = NotamCache(redis, settings.prompt_version, backend.model_id) if redis is not None else None
    svc = NotamService(backend, NotamRepository(fake_db), ReviewQueue(fake_db), bus=bus, cache=cache, settings=settings)
    return svc, bus


def test_accepted_notam_is_saved_and_published(fake_db):
    svc, bus = make(fake_db)
    out = svc.parse("A1234/26", "JFK", RWY)
    assert out.status == "ACCEPTED" and not out.issues
    [event] = bus.messages["notam.parsed.v1"]
    contracts.validate("notam.parsed.v1", event)
    assert event["runway"] == "04L/22R" and event["capacity_effect"] == "REDUCED"
    assert svc.repo.get("A1234/26")["status"] == "ACCEPTED"
    assert fake_db["llm_calls"].count_documents({"ok": True}) == 1
    assert out.to_dict()["parsed"]["airport"] == "KJFK"


def test_same_text_is_never_parsed_twice(fake_db):
    backend = StandInLlm()
    svc, _ = make(fake_db, backend, FakeRedis())
    svc.parse("A1234/26", "JFK", RWY)
    second = svc.parse("A1234/26", "JFK", RWY)
    assert second.cached and second.status == "ACCEPTED"
    assert backend.calls == 1


def test_unsure_notam_goes_to_review_and_can_be_confirmed(fake_db):
    svc, bus = make(fake_db)
    out = svc.parse("B2001/26", "SFO", ILS_EST)
    assert out.status == "REVIEW" and any("confidence" in i for i in out.issues)
    assert not bus.messages["notam.parsed.v1"]
    assert [i["notam_id"] for i in svc.review.list()] == ["B2001/26"]
    done = svc.confirm("B2001/26", "dispatcher-7")
    assert done.status == "CONFIRMED"
    [event] = bus.messages["notam.parsed.v1"]
    assert event["confirmed_by"] == "dispatcher-7"
    assert svc.review.get("B2001/26")["status"] == "RESOLVED"
    assert svc.repo.get("B2001/26")["status"] == "CONFIRMED"
    with pytest.raises(ReviewError, match="already"):
        svc.confirm("B2001/26", "x")


def test_llm_failure_is_queued_never_dropped(fake_db):
    svc, _ = make(fake_db, Broken())
    out = svc.parse("A1234/26", "JFK", RWY)
    assert out.status == "REVIEW" and out.issues == ["llm: timeout"] and out.parsed is None
    assert fake_db["llm_calls"].count_documents({"ok": False}) == 1
    with pytest.raises(ReviewError, match="not a valid NOTAM"):
        svc.confirm("A1234/26", "x")
    fixed = svc.correct("A1234/26", "ops", standin.parse(RWY))
    assert fixed.status == "CORRECTED" and fixed.parsed.confidence == 1.0


def test_correction_must_still_match_the_text(fake_db):
    svc, _ = make(fake_db)
    svc.parse("B2001/26", "SFO", ILS_EST)
    with pytest.raises(ReviewError) as err:
        svc.correct("B2001/26", "ops", {"runway": "01L"})
    assert any("runway" in i for i in err.value.issues)
    with pytest.raises(ReviewError, match="not in the review queue"):
        svc.correct("Z0000/26", "ops", {})


def test_mismatched_id_and_schema_failure_go_to_review(fake_db):
    svc, _ = make(fake_db)
    assert svc.parse("X9999/26", "JFK", RWY).status == "REVIEW"
    svc2, _ = make(fake_db, Fixed({"notam_id": "A1234/26"}))
    out = svc2.parse("A1234/26", "JFK", RWY.replace("A1234", "A1234"))
    assert out.status == "REVIEW" and out.issues[0].startswith("schema")
    assert svc2.review.get("A1234/26")["proposal"] == {"notam_id": "A1234/26"}


def test_raw_events_from_the_bus(fake_db):
    svc, bus = make(fake_db)
    outcomes = []
    bus.subscribe("notam.raw.v1", lambda e: outcomes.append(svc.handle_raw(e)))
    bus.publish("notam.raw.v1", "A1234/26", {"notam_id": "A1234/26", "station": "JFK", "text": RWY})
    assert outcomes[0].status == "ACCEPTED" and len(bus.messages["notam.parsed.v1"]) == 1


def test_no_bus_means_no_event(fake_db):
    svc = NotamService(StandInLlm(), NotamRepository(fake_db), ReviewQueue(fake_db))
    assert svc.parse("A1234/26", "JFK", RWY).event is None


def test_repository_rejects_unknown_status(fake_db):
    with pytest.raises(ValueError):
        NotamRepository(fake_db).save("x", "JFK", "t", "MAYBE", None, [])


def test_a_repeated_message_keeps_a_persons_decision(fake_db):
    svc, bus = make(fake_db)
    raw = {"notam_id": "B2001/26", "station": "SFO", "text": ILS_EST}
    svc.handle_raw(raw)
    svc.confirm("B2001/26", "ops-anna")
    again = svc.handle_raw(raw)
    assert again.status == "CONFIRMED" and again.parsed.runway == "28R" and again.event is None
    stored = svc.repo.get("B2001/26")
    assert (stored["status"], stored["confirmed_by"]) == ("CONFIRMED", "ops-anna")
    assert svc.review.list() == [] and len(bus.messages["notam.parsed.v1"]) == 1
    changed = svc.handle_raw(raw | {"text": ILS_EST.replace("28R", "28L")})
    assert changed.status == "REVIEW", "another text is another decision"


def test_a_decision_the_broker_did_not_take_stays_open(fake_db):
    svc, bus = make(fake_db)
    svc.parse("B2001/26", "SFO", ILS_EST)

    class Down:
        def publish(self, *args):
            raise DeliveryError("broker away")

    svc.bus = Down()
    with pytest.raises(DeliveryError):
        svc.confirm("B2001/26", "ops-anna")
    assert [i["notam_id"] for i in svc.review.list()] == ["B2001/26"]
    svc.bus = bus
    assert svc.confirm("B2001/26", "ops-anna").status == "CONFIRMED"
    assert len(bus.messages["notam.parsed.v1"]) == 1


def test_two_reviewers_at_once_publish_one_reading(fake_db):
    svc, bus = make(fake_db)
    svc.parse("B2001/26", "SFO", ILS_EST)
    refused = []

    class Slow:
        """While the first decision waits for the broker, a second person decides the same NOTAM."""

        def publish(self, *args):
            svc.bus = bus
            with pytest.raises(ReviewError, match="already") as err:
                svc.correct("B2001/26", "ops-bob", {})
            refused.append(err.value)
            return bus.publish(*args)

    svc.bus = Slow()
    assert svc.confirm("B2001/26", "ops-anna").status == "CONFIRMED"
    assert len(refused) == 1
    assert [e["confirmed_by"] for e in bus.messages["notam.parsed.v1"]] == ["ops-anna"]
    assert svc.repo.get("B2001/26")["confirmed_by"] == "ops-anna"


def test_a_claim_ends_by_itself_when_its_pod_is_gone(fake_db, monkeypatch):
    svc, _ = make(fake_db)
    svc.parse("B2001/26", "SFO", ILS_EST)
    assert svc.review.claim("B2001/26") and not svc.review.claim("B2001/26")
    assert [i["notam_id"] for i in svc.review.list()] == ["B2001/26"], "a claimed NOTAM still shows in the queue"
    later = store._now() + timedelta(seconds=store.CLAIM_S + 1)
    monkeypatch.setattr(store, "_now", lambda: later)
    assert svc.confirm("B2001/26", "ops-anna").status == "CONFIRMED"


def test_a_claim_that_cannot_be_given_back_does_not_hide_the_cause(fake_db):
    svc, _ = make(fake_db)
    svc.parse("B2001/26", "SFO", ILS_EST)

    def away(*args):
        raise ConnectionError("mongo away")

    svc.repo.save = svc.review.release = away
    with pytest.raises(ConnectionError, match="mongo away"):
        svc.confirm("B2001/26", "ops-anna")


def test_daily_hours_are_counted_apart_from_an_unsure_model(fake_db):
    svc, _ = make(fake_db)
    assert svc.parse("A1234/26", "JFK", RWY.replace("\nE)", "\nD) 0600-0800 DAILY\nE)")).status == "REVIEW"
    count = svc.metrics.registry.get_sample_value
    labels = {"service": "notam-service", "topic": "notam.parsed.v1"}
    assert count("crewops_events_total", labels | {"outcome": "review_daily_hours"}) == 1
    assert count("crewops_events_total", labels | {"outcome": "review"}) is None
