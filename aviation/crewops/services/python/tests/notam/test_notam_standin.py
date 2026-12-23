# Author: Animesh Kumar Dubey
from notam_fakes import ILS_EST, RWY, TWY

from crewops.notam import standin


def test_runway_closure_is_read_and_normalised():
    out = standin.parse(RWY)
    assert out["notam_id"] == "A1234/26"
    assert out["airport"] == "KJFK"
    assert out["type"] == "RWY_CLOSED"
    assert out["runway"] == "04L/22R"
    assert out["start"] == "2026-12-23T14:00:00Z" and out["end"] == "2026-12-23T20:00:00Z"
    assert out["capacity_effect"] == "REDUCED" and out["capacity_reduction_pct"] == 25
    assert out["confidence"] == 0.95


def test_estimated_end_lowers_confidence():
    out = standin.parse(ILS_EST)
    assert out["type"] == "ILS_US" and out["runway"] == "28R"
    assert out["end_estimated"] is True
    assert out["confidence"] == 0.7


def test_taxiway_and_other_types():
    assert standin.parse(TWY)["taxiway"] == "S"
    assert standin.classify("AD CLSD TO ALL TFC") == "AD_CLOSED"
    assert standin.classify("OBST LGT U/S ON CRANE") == "OBST_LIGHTS_US"
    assert standin.classify("FUEL JET A1 NOT AVBL") == "FUEL_UNAVAILABLE"
    assert standin.classify("TFR ACT 30NM RADIUS") == "AIRSPACE_RESTRICTION"
    assert standin.classify("BIRD ACTIVITY") == "OTHER"


def test_unknown_text_and_missing_items_get_low_confidence():
    out = standin.parse("E) BIRD ACTIVITY IN VICINITY")
    assert out["type"] == "OTHER" and out["notam_id"] == "UNKNOWN" and out["airport"] == "ZZZZ"
    assert out["confidence"] <= 0.2


def test_permanent_end_and_qcode_disagreement():
    text = RWY.replace("C) 2612232000", "C) PERM").replace("QMRLC", "QFUAU")
    out = standin.parse(text)
    assert out["confidence"] <= 0.3
    assert out["end"] > out["start"]
    assert standin.parse(RWY.replace("QMRLC", "QFUAU"))["confidence"] == 0.6


def test_ils_without_runway():
    out = standin.parse(RWY.replace("RWY 22R/04L CLSD DUE TO MAINT", "ILS U/S"))
    assert out["type"] == "ILS_US" and out["runway"] is None and out["confidence"] == 0.4


def test_normalisers():
    assert standin.norm_end("4L") == "04L"
    assert standin.norm_end("xx") == "xx"
    assert standin.norm_runway("22R/4L") == "04L/22R"
    assert standin.norm_runway(None) is None
