# Author: Animesh Kumar Dubey
from datetime import datetime

import pytest

from crewops.briefing.facts import FactSheet, airport_twin, flight_of, fmt_num, fmt_pct, fmt_time, is_airport_code
from crewops.briefing.grounding import GroundingCheck
from crewops.briefing.template import render


def test_fact_sheet_is_built_from_events_and_sorted(facts):
    assert [r.crew_id for r in facts.risks] == ["CR0077", "CR0042"]  # highest risk first
    [plan] = facts.plans
    assert [o.rank for o in plan.options] == [1, 2] and (plan.scenario_id, plan.status) == ("s1", "OPTIMAL")
    assert facts.risks[1].flights == ["AA123", "AA456"]
    assert facts.notams[0].start.tzinfo is not None
    assert {"JFK", "KJFK", "ORD", "BOS", "KBOS"} <= facts.airports()
    empty = FactSheet.build("S1", now=datetime(2026, 12, 23, 6, 0))
    assert empty.risks == [] and empty.generated_at.tzinfo is not None


def test_formatters():
    assert fmt_time(datetime(2026, 12, 3, 4, 5)) == "3 Dec 04:05Z"
    assert fmt_pct(0.426) == "43%" and fmt_num(1250.0) == "1,250" and fmt_num(2.5) == "2.5"
    assert flight_of("B61234-BOS-20261223T2100") == "B61234"
    assert is_airport_code("JFK") and is_airport_code("KJFK") and not is_airport_code("RWYX")
    assert airport_twin("JFK") == "KJFK" and airport_twin("KJFK") == "JFK" and airport_twin("ZZ") is None


@pytest.mark.parametrize("audience", ["dispatcher", "crew"])
def test_template_is_always_grounded(facts, audience):
    text = render(facts, audience)
    result = GroundingCheck().check(text, facts)
    assert result.grounded, result.ungrounded
    assert "CR0042" in text and "A1234/26" in text
    assert ("cost 1,250" in text) == (audience == "dispatcher")


def test_template_covers_empty_and_status_only_sheets():
    sheet = FactSheet.build(
        "S1",
        risk_event={"threshold": 0.3, "items": []},
        plan_events=[{"scenario_id": "s", "status": "NO_LEGAL_PLAN", "options": []}],
        now=datetime(2026, 12, 23, 6, 0),
    )
    text = render(sheet)
    assert "No crew is above the 30% risk threshold." in text and "NO_LEGAL_PLAN" in text
    assert GroundingCheck().check(text, sheet).grounded
    with pytest.raises(ValueError):
        render(sheet, "passengers")


@pytest.mark.parametrize(
    "invented",
    [
        "Crew CR0042 has a 55% chance of a breach.",  # a number not in the facts
        "Runway closed until 21:00Z.",  # a time not in the facts
        "Flight AA999 is affected.",  # a flight number not in the facts
        "Divert to LAX.",  # an airport not in the facts
        "Crew CR9999 replaces CR0042.",  # a crew id not in the facts
        "Leg AA123-LAX is late.",  # a known flight with an invented airport
    ],
)
def test_invented_facts_fail(facts, invented):
    result = GroundingCheck().check(invented, facts)
    assert not result.grounded and result.ungrounded


def test_grounded_free_text_passes(facts):
    text = (
        "Dispatch: CR0077 61% missed connection on P-1002; option opt-1 (rank 1) swaps CR0042 with CR0091. "
        "JFK RWY 04L/22R reduced from 14:00Z to 20:00Z, KJFK wind 22 kt gusting 35 kt. ILS and ATC normal. "
        "Flight AA123-JFK and B61234 noted."
    )
    result = GroundingCheck().check(text, facts)
    assert result.grounded, result.ungrounded


def test_a_reserve_change_names_who_steps_in_and_who_steps_out():
    """The solver's own change list, not a hand-written sample: crew_id leaves, other_crew_id is the reserve."""
    from types import SimpleNamespace

    from crewops.solver.ranker import PlanRanker

    seat = SimpleNamespace(
        pairing_id="P-0081", rank="CA", move="RESERVE", crew_id="C-0555", variant=0, deadhead_leg=None
    )
    pairing = SimpleNamespace(original={"CA": "C-0193"}, remaining_legs=[])
    compiled = SimpleNamespace(
        pairings={"P-0081": pairing}, variant=lambda pid, v: SimpleNamespace(cancelled=[], deadhead=None)
    )
    solution = SimpleNamespace(options=[seat], cancelled=set(), variants={"P-0081": 0}, deadheads={})
    ranker = PlanRanker.__new__(PlanRanker)
    ranker.compiled = compiled
    changes = ranker.changes(solution)
    options = [{"option_id": "o1", "rank": 1, "cost": 1.0, "robustness": 0.5, "changes": changes}]
    sheet = FactSheet.build("S1", plan_events=[{"scenario_id": "s", "status": "OPTIMAL", "options": options}])
    assert "reserve crew C-0555 takes pairing P-0081 from crew C-0193" in render(sheet)


def test_without_a_risk_run_the_text_claims_nothing_about_risk():
    text = render(FactSheet.build("S1"))
    assert "No risk run seen yet" in text and "No crew is above" not in text
    clear = render(FactSheet.build("S1", {"threshold": 0.3, "items": []}))
    assert "No crew is above the 30% risk threshold." in clear


def test_each_scenario_keeps_its_plan():
    plan = {"option_id": "o1", "rank": 1, "cost": 10.0, "robustness": 0.5, "changes": []}
    events = [
        {"scenario_id": "atl", "status": "OPTIMAL", "options": [plan | {"option_id": "atl-1"}]},
        {"scenario_id": "ord", "status": "NO_LEGAL_PLAN", "options": []},
    ]
    sheet = FactSheet.build("S1", plan_events=events)
    text = render(sheet)
    assert "Recovery options for scenario atl: 1. Plan status OPTIMAL." in text and "Option 1 (atl-1)" in text
    assert "Recovery plan status for scenario ord: NO_LEGAL_PLAN." in text
    assert GroundingCheck().check(text, sheet).grounded
