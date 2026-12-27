# Author: Animesh Kumar Dubey
import pytest
from notam_fakes import ILS_EST, RWY, TWY

from crewops.notam import standin
from crewops.notam.schema import ParsedNotam, llm_json_schema
from crewops.notam.validator import NotamValidator, runway_ends_in


@pytest.fixture
def v() -> NotamValidator:
    return NotamValidator(0.8)


def test_good_answer_passes(v):
    result = v.validate(standin.parse(RWY), RWY)
    assert result.ok, result.issues
    assert v.validate(result.parsed, RWY).ok  # already a model


def test_schema_failure_is_reported(v):
    result = v.validate({"airport": "jfk"}, RWY)
    assert result.parsed is None and not result.ok
    assert result.issues[0].startswith("schema:")


def test_low_confidence_goes_to_review(v):
    result = v.validate(standin.parse(ILS_EST), ILS_EST)
    assert any("confidence" in i for i in result.issues)
    assert v.validate(standin.parse(ILS_EST), ILS_EST, machine=False).ok


def bad(field, value, text=RWY):
    return standin.parse(text) | {field: value}


@pytest.mark.parametrize(
    "field,value,expect",
    [
        ("notam_id", "A9999/26", "notam_id"),
        ("airport", "KXYZ", "known ICAO"),
        ("airport", "KLGA", "item A"),
        ("runway", "13L/31R", "not named"),
        ("runway", "04L/22L", "does not belong"),
        ("runway", None, "needs a runway"),
        ("start", "2026-12-23T15:00:00Z", "item B"),
        ("end", "2026-12-23T13:00:00Z", "not after start"),
        ("type", "AD_CLOSED", "CLOSED"),
    ],
)
def test_each_check_can_fail(v, field, value, expect):
    result = v.validate(bad(field, value), RWY)
    assert any(expect in issue for issue in result.issues), result.issues


def test_taxiway_and_unknown_airport_runways(v):
    result = v.validate(bad("taxiway", "Q", TWY), TWY)
    assert any("taxiway" in i for i in result.issues)
    text = RWY.replace("KJFK", "KTEB")
    result = NotamValidator(0.8).validate(standin.parse(text), text)
    assert not any("belong" in i for i in result.issues)  # no runway table for KTEB, so no ownership check


def test_end_missing_from_text(v):
    text = RWY.replace("C) 2612232000", "C) PERM")
    assert any("item C" in i for i in v.validate(standin.parse(text), text).issues)


def test_helpers():
    assert runway_ends_in("RWY 4L/22R CLSD. THR 13L") == {"04L", "22R", "13L"}
    schema = llm_json_schema()
    assert set(schema["required"]) == set(ParsedNotam.model_fields)


def test_event_and_doc_shapes():
    parsed = ParsedNotam.model_validate(standin.parse(RWY) | {"start": "2026-12-23T14:00:00"})
    doc = parsed.to_doc()
    assert doc["start"] == "2026-12-23T14:00:00Z"
    event = parsed.to_event("JFK", "ops1")
    assert event["closure_end"] == "2026-12-23T20:00:00Z" and event["confirmed_by"] == "ops1"


# A machine's reading is compared with the words of the text -----------------------------------------------
CLOSURE = (
    "A1001/26 NOTAMN\nQ) KZTL/QMRLC/IV/NBO/A/000/999/3338N08426W005\nA) KATL B) 2612231400 C) 2612232000{end}\n"
    "E) RWY 08L/26R CLSD. RWY 10/28 AVBL"
)
NO_EFFECT = {"capacity_effect": "NONE", "capacity_reduction_pct": 0}


@pytest.mark.parametrize(
    "fields,end,expect",
    [
        ({"runway": "10/28"}, "", "closed runway"),  # the open one
        (NO_EFFECT, "", "capacity"),
        ({"type": "OTHER", "runway": None, **NO_EFFECT}, "", "reads as RWY_CLOSED"),
        ({"type": "FUEL_UNAVAILABLE", "runway": None, **NO_EFFECT}, "", "reads as RWY_CLOSED"),
        ({"capacity_reduction_pct": 99}, "", "capacity"),
        ({"capacity_effect": "CLOSED", "capacity_reduction_pct": 100}, "", "capacity"),
        ({"end_estimated": False}, " EST", "EST"),
    ],
)
def test_a_wrong_machine_reading_goes_to_review_and_a_person_may_overrule(v, fields, end, expect):
    text = CLOSURE.format(end=end)
    right = standin.parse(text) | {"confidence": 0.95}
    assert v.validate(right, text).ok, "the right reading passes"
    issues = v.validate(right | fields, text).issues
    assert any(expect in i for i in issues), issues
    if "runway" not in fields:
        assert v.validate(right | fields, text, machine=False).ok


def test_two_closed_runways_need_a_person_because_the_event_holds_one(v):
    text = CLOSURE.format(end="").replace("AVBL", "CLSD")
    assert any("08L/26R" in i and "10/28" in i for i in v.validate(standin.parse(text), text).issues)


@pytest.mark.parametrize("item_d", ["\nD) 0600-0800 DAILY", " D) DAILY 0600-0800"])
def test_daily_hours_need_a_person(v, item_d):
    text = CLOSURE.format(end=item_d)
    assert any("item D" in i for i in v.validate(standin.parse(text), text).issues)
    assert v.validate(standin.parse(text), text, machine=False).ok
