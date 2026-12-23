# Author: Animesh Kumar Dubey
"""The duty rule set: loading, limit bands and each kind of check."""

import copy
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from crewops.common.paths import rules_dir
from crewops.common.rules import Leg, RuleSet, legs_from_json

NY = ZoneInfo("America/New_York")


@pytest.fixture(scope="module")
def body():
    return json.loads((rules_dir() / "part117.json").read_text())


@pytest.fixture(scope="module")
def rules(body):
    return RuleSet.from_dict(body)


def _day(rules, day, legs):
    """A duty on `day` (1-based in January 2026) from (start hour, block hours) pairs, local New York time."""
    out = []
    for start, block in legs:
        dep = datetime(2026, 1, day, 0, 0, tzinfo=NY) + timedelta(hours=start)
        out.append(Leg(dep, dep + timedelta(hours=block), False, f"L{day}-{start}"))
    return rules.duty(out)


def test_load_reads_the_packaged_rule_set(rules):
    loaded = RuleSet.load()
    assert loaded.rule_set_id == rules.rule_set_id == "faa-part117-simplified"
    assert loaded.report_before == timedelta(minutes=60) and loaded.release_after == timedelta(minutes=30)
    assert rules.rule("min_rest")["hours"] == 10 and rules.rule("no_such_rule") is None


def test_unknown_rule_type_is_refused(body):
    bad = copy.deepcopy(body)
    bad["rules"].append({"code": "X", "type": "moon_phase"})
    with pytest.raises(ValueError, match="unknown rule type moon_phase"):
        RuleSet.from_dict(bad)


def test_defaults_when_report_and_release_are_not_given(body):
    bare = {
        k: v for k, v in body.items() if k not in ("report_before_departure_minutes", "release_after_arrival_minutes")
    }
    rs = RuleSet.from_dict(bare)
    assert rs.report_before == timedelta(minutes=60) and rs.release_after == timedelta(minutes=30)


def test_a_report_time_outside_every_band_is_an_error(body, rules):
    gappy = copy.deepcopy(body)
    for rule in gappy["rules"]:
        if rule["type"] == "fdp_max_table":
            rule["bands"] = [{"from": "00:00", "to": "05:59", "hours": [9] * 7}]
    rs = RuleSet.from_dict(gappy)
    duty = _day(rs, 5, [(9, 2)])  # reports at 08:00
    with pytest.raises(ValueError, match="no band covers 08:00"):
        rs.fdp_limit(duty)
    assert rules.fdp_limit(_day(rules, 5, [(9, 2)])) > 9


def test_flight_time_over_the_table_breaks_flight_time_max_only(rules):
    long_haul = _day(rules, 10, [(8, 9.5)])  # FDP 10.5 h, flight time 9.5 h against 9 h by day
    verdict = rules.check([], long_haul)
    assert verdict.codes == ["FLIGHT_TIME_MAX"]
    assert "flight time 9.50 h over 9.00 h" in verdict.violations[0].detail


def test_short_rest_breaks_min_rest(rules):
    late = _day(rules, 3, [(12, 4), (17, 4)])  # released 21:30
    early = _day(rules, 4, [(6, 2)])  # reports 05:00, 7.5 h later
    verdict = rules.check([late], early)
    assert verdict.codes == ["MIN_REST"] and "rest 7.50 h under 10 h" in verdict.violations[0].detail
    assert rules.check([late], _day(rules, 4, [(9, 2)])).legal  # 10.5 h of rest


def test_too_many_duty_hours_in_a_week_breaks_the_cumulative_limit(rules):
    week = [_day(rules, d, [(8, 4), (13, 4)]) for d in range(1, 7)]  # 10 h FDP a day, 8 h flown
    assert all(d.fdp_hours == pytest.approx(10.0) for d in week)
    seventh = _day(rules, 7, [(8, 4), (13, 4)])
    verdict = rules.check(week, seventh)
    assert verdict.codes == ["FDP_168H"]
    assert "70.00 h in 168 h over 60 h" in verdict.violations[0].detail
    assert rules.check(week[:4], seventh).legal  # 50 h in the window


def test_legs_from_json_reads_deadheads_and_ids():
    legs = legs_from_json(
        [
            {
                "dep": "2026-01-02T08:00:00-05:00",
                "arr": "2026-01-02T10:00:00-05:00",
                "deadhead": True,
                "leg_id": "DL1-ATL",
            },
            {"dep": "2026-01-02T11:00:00-05:00", "arr": "2026-01-02T12:30:00-05:00"},
        ]
    )
    assert legs[0].deadhead and legs[0].leg_id == "DL1-ATL" and legs[0].block_hours == 2.0
    assert not legs[1].deadhead and legs[1].leg_id == "" and legs[1].block_hours == 1.5
