"""The vectorised breach arithmetic must agree with RuleSet.check."""

# Author: Animesh Kumar Dubey
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from crewops.common.rules import Leg, RuleSet
from crewops.risk.scorer import BreachScorer, LegTable, check_codes, delayed_duty, make_spec


def test_vectorised_codes_match_ruleset_check_on_sampled_paths(engine, storm_day, forecast):
    day = storm_day.service_date
    paths = engine.sample(day, forecast, "agree", n_paths=60)
    scorer = engine.scorer(day)
    world = engine.world
    table = engine.table(day)
    compared = hits = 0
    for spec in engine.specs(day):
        pairing = world.pairings[spec.pairing_id]
        legs = [world.leg(x, x in pairing.deadhead) for x in spec.leg_ids]
        hist, nxt = engine.crew_context(spec.crew_id, spec.leg_ids[0], spec.leg_ids[-1])
        res = scorer.evaluate(spec, paths.dep, paths.arr)
        for k in range(0, paths.n, 6):
            idx = [table.index[x] for x in spec.leg_ids]
            duty = delayed_duty(world.rules, legs, list(paths.dep[k, idx]), list(paths.arr[k, idx]))
            expect = check_codes(world.rules, hist, duty, nxt)
            got = {code for code, arr in res.codes.items() if arr[k]}
            assert got == expect, (spec.crew_id, k)
            assert bool(res.breach[k]) == bool(expect)
            compared += 1
            hits += bool(expect)
    assert compared > 500 and hits > 5


def _table(rows):
    frame = pd.DataFrame(rows, columns=["leg_id", "tail_no", "origin", "dest", "sched_dep", "sched_arr"])
    return LegTable.from_frame(frame)


def test_cumulative_rest_and_connection_cases_match_ruleset():
    rules = RuleSet.load()
    ny = ZoneInfo("America/New_York")
    base = datetime(2026, 3, 9, 8, 0, tzinfo=ny)
    hist = []
    for d in range(5, 0, -1):
        rep = base - timedelta(days=d)
        legs = [
            Leg(rep + timedelta(hours=1), rep + timedelta(hours=4), False, f"h{d}a"),
            Leg(rep + timedelta(hours=5), rep + timedelta(hours=9, minutes=50), False, f"h{d}b"),
        ]
        hist.append(rules.duty(legs))
    assert 45 < sum(d.fdp_hours for d in hist) < 54
    rows, legs = [], []
    starts = [(0, 2, "T1"), (3, 5, "T2")]
    for i, (a, b, tail) in enumerate(starts):
        dep, arr = base + timedelta(hours=a), base + timedelta(hours=b)
        legs.append(Leg(dep, arr, False, f"L{i}"))
        rows.append(
            (
                f"L{i}",
                tail,
                "ATL",
                "BOS" if i == 0 else "ATL",
                pd.Timestamp(dep).tz_convert("UTC"),
                pd.Timestamp(arr).tz_convert("UTC"),
            )
        )
    table = _table(rows)
    nxt = rules.duty([Leg(base + timedelta(hours=16, minutes=30), base + timedelta(hours=18), False, "N0")])
    spec = make_spec(rules, table, "C1", "P1", legs, hist, nxt)
    assert spec.connections == [(0, 1)]
    dep = np.array([[0.0, 0.0], [0.0, 0.0], [0.0, 300.0], [150.0, 30.0]])
    arr = np.array([[0.0, 0.0], [0.0, 70.0], [0.0, 300.0], [150.0, 30.0]])
    res = BreachScorer(rules, table).evaluate(spec, dep, arr)
    for k in range(4):
        duty = delayed_duty(rules, legs, list(dep[k]), list(arr[k]))
        expect = check_codes(rules, hist, duty, nxt)
        assert {c for c, v in res.codes.items() if v[k]} == expect
    assert res.breach.tolist() == [False, True, True, True]
    assert res.codes["MIN_REST"][1] and not res.codes["FDP_168H"][1] and res.codes["FDP_168H"][2]
    assert res.missed.tolist() == [False, False, False, True]


def test_rest_before_today_is_fixed():
    rules = RuleSet.load()
    ny = ZoneInfo("America/New_York")
    t = datetime(2026, 3, 9, 8, 0, tzinfo=ny)
    prev = rules.duty([Leg(t - timedelta(hours=10), t - timedelta(hours=2), False, "p")])
    leg = Leg(t, t + timedelta(hours=2), False, "L0")
    table = _table(
        [("L0", "T", "ATL", "BOS", pd.Timestamp(leg.dep).tz_convert("UTC"), pd.Timestamp(leg.arr).tz_convert("UTC"))]
    )
    spec = make_spec(rules, table, "C", "P", [leg], [prev], None)
    assert spec.rest_before_violation
    res = BreachScorer(rules, table).evaluate(spec, np.zeros((3, 1)), np.zeros((3, 1)))
    assert res.codes["MIN_REST"].all()
    assert check_codes(rules, [prev], delayed_duty(rules, [leg], [0.0], [0.0]), None) == {"MIN_REST"}
    assert len(table) == 1


def test_delayed_duty_keeps_scheduled_report():
    rules = RuleSet.load()
    t = datetime(2026, 3, 9, 8, 0, tzinfo=ZoneInfo("America/Chicago"))
    duty = delayed_duty(rules, [Leg(t, t + timedelta(hours=2))], [45.0], [50.0])
    assert duty.report == t - timedelta(hours=1)
    assert duty.fdp_hours == pytest.approx(3 + 50 / 60)


def test_rest_before_today_needs_both_a_rest_rule_and_an_earlier_duty():
    import json

    from crewops.common.paths import rules_dir

    rules = RuleSet.load()
    ny = ZoneInfo("America/New_York")
    t = datetime(2026, 3, 9, 8, 0, tzinfo=ny)
    prev = rules.duty([Leg(t - timedelta(hours=10), t - timedelta(hours=2), False, "p")])
    later = rules.duty([Leg(t + timedelta(days=2), t + timedelta(days=2, hours=1), False, "q")])
    leg = Leg(t, t + timedelta(hours=2), False, "L0")
    table = _table(
        [("L0", "T", "ATL", "BOS", pd.Timestamp(leg.dep).tz_convert("UTC"), pd.Timestamp(leg.arr).tz_convert("UTC"))]
    )
    # Only a duty after today in the history: nothing to rest from.
    assert not make_spec(rules, table, "C", "P", [leg], [later], None).rest_before_violation
    body = json.loads((rules_dir() / "part117.json").read_text())
    body["rules"] = [r for r in body["rules"] if r["type"] != "min_rest"]
    no_rest = RuleSet.from_dict(body)
    spec = make_spec(no_rest, table, "C", "P", [leg], [prev], None)
    assert not spec.rest_before_violation  # the same short rest, but no rule asks for rest
    res = BreachScorer(no_rest, table).evaluate(spec, np.zeros((2, 1)), np.zeros((2, 1)))
    assert "MIN_REST" not in res.codes or not res.codes["MIN_REST"].any()


def test_a_duty_cut_by_the_window_start_scores_as_ruleset_check_does():
    """The 168 h window ends at the delayed last arrival, so a delay also moves the part of an old duty it holds."""
    rules = RuleSet.load()
    ny = ZoneInfo("America/New_York")

    def at(day, hour):
        return datetime(2026, 6, day, hour, tzinfo=ny)

    hist = [
        rules.duty([Leg(at(d, 10), at(d, 12), False, f"w{d}a"), Leg(at(d, 19), at(d, 21), False, f"w{d}b")])
        for d in range(1, 6)
    ]
    legs = [Leg(at(8, 6), at(8, 9), False, "P0"), Leg(at(8, 12), at(8, 15), False, "P1")]
    rows = [
        (x.leg_id, "T1", "ATL", "ATL", pd.Timestamp(x.dep).tz_convert("UTC"), pd.Timestamp(x.arr).tz_convert("UTC"))
        for x in legs
    ]
    table = _table(rows)
    spec = make_spec(rules, table, "C1", "P1", legs, hist, None)
    arr = np.array([[0.0, 0.0], [0.0, 120.0], [0.0, 400.0]])
    res = BreachScorer(rules, table).evaluate(spec, np.zeros_like(arr), arr)
    for k in range(3):
        duty = delayed_duty(rules, legs, [0.0, 0.0], list(arr[k]))
        assert {c for c, hit in res.codes.items() if hit[k]} == check_codes(rules, hist, duty, None), k
    assert res.codes["FDP_168H"].tolist() == [True, True, True]
