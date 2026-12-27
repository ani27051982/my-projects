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


def test_rest_is_real_time_on_a_clock_change_night(rules):
    """8 March 2026: 02:00 becomes 03:00 in New York, so ten hours on the wall clock are nine real hours."""
    evening = rules.duty([Leg(datetime(2026, 3, 7, 16, tzinfo=NY), datetime(2026, 3, 7, 20, tzinfo=NY))])
    morning = rules.duty([Leg(datetime(2026, 3, 8, 7, 30, tzinfo=NY), datetime(2026, 3, 8, 9, 30, tzinfo=NY))])
    verdict = rules.check([evening], morning)
    assert verdict.codes == ["MIN_REST"] and "rest 9.00 h under 10 h" in verdict.violations[0].detail


def test_flight_time_and_duty_times_are_real_time_across_a_clock_change(rules):
    """A leg from 01:00 to 05:00 on that night lasts three hours; report and release move by real minutes."""
    night = rules.duty([Leg(datetime(2026, 3, 8, 1, tzinfo=NY), datetime(2026, 3, 8, 5, tzinfo=NY))])
    assert night.legs[0].block_hours == 3.0 and night.flight_hours == 3.0 and night.fdp_hours == 4.0
    after = rules.duty([Leg(datetime(2026, 3, 8, 3, 30, tzinfo=NY), datetime(2026, 3, 8, 5, tzinfo=NY))])
    assert (after.report.hour, after.report.minute) == (1, 30)  # one real hour before 03:30


def _two_legs(rules, day, *hours):
    a, b, c, d = (datetime(2026, 6, day, h, tzinfo=NY) for h in hours)
    return rules.duty([Leg(a, b, False, f"W{day}a"), Leg(c, d, False, f"W{day}b")])


def test_a_duty_partly_inside_the_168_hour_window_counts_with_the_part_inside(rules):
    """Five duties of 12 h (reports 09:00) and a proposed one ending at 15:00 a week after the first day: the window
    opens at 15:00 on day 1, inside its duty, so six of its twelve hours count."""
    history = [_two_legs(rules, day, 10, 12, 19, 21) for day in range(1, 6)]
    proposed = _two_legs(rules, 8, 6, 9, 12, 15)
    assert [d.fdp_hours for d in history] == [12.0] * 5 and proposed.fdp_hours == 10.0
    verdict = rules.check(history, proposed)
    assert verdict.codes == ["FDP_168H"]
    assert "64.00 h in 168 h over 60 h" in verdict.violations[0].detail


def test_flight_hours_in_the_window_count_leg_by_leg(body):
    """The 672 h rule with a small limit: the first leg lies before the window, the second is cut by its start."""
    small = copy.deepcopy(body)
    for rule in small["rules"]:
        if rule["type"] == "cumulative_flight_time":
            rule["max_hours"] = 5.5
    rs = RuleSet.from_dict(small)
    first = _two_legs(rs, 1, 8, 10, 12, 16)  # legs 08-10 and 12-16
    proposed = _two_legs(rs, 29, 7, 9, 13, 14)  # three hours flown, last arrival 14:00, so the window opens at 14:00
    assert rs.check([first], proposed).legal  # 2 + 3 h
    last = _two_legs(rs, 29, 7, 9, 12, 13)  # last arrival 13:00: three hours of the second leg are inside
    verdict = rs.check([first], last)
    assert "6.00 h in 672 h over 5.5 h" in verdict.violations[0].detail


@pytest.mark.parametrize("path", sorted((rules_dir() / "fixtures").glob("*.json")), ids=lambda p: p.stem)
def test_shared_fixtures_get_the_same_verdict_as_the_java_guard(path):
    case = json.loads(path.read_text())
    rules = RuleSet.load(rules_dir() / case["rule_set"])
    history = [rules.duty(legs_from_json(d)) for d in case["history"]]
    verdict = rules.check(history, rules.duty(legs_from_json(case["proposed"])))
    assert {"legal": verdict.legal, "violations": verdict.codes} == case["expect"], case["why"]
