"""Tests for the Monte Carlo risk engine, the baseline and clustering."""
# Author: Animesh Kumar Dubey
from datetime import date

import numpy as np
import pandas as pd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from crewops.common import contracts
from crewops.common.bus import envelope
from crewops.risk import engine as eng
from crewops.risk.cluster import _UnionFind, assign_clusters


def test_run_scores_every_crew_and_emits_contract_items(engine, storm_day, forecast):
    run = engine.run(forecast)
    assert run.day == storm_day.service_date
    assert len(run.crews) == len(engine.world.duties_on(run.day))
    assert all(0 <= c.p_breach <= 1 and 0 <= c.p_missed <= 1 for c in run.crews)
    assert run.items and run.clusters
    contracts.validate("risk.items.v1", envelope({"run_id": run.run_id, "threshold": run.threshold,
                                                  "items": run.items}))
    hot = {i["crew_id"] for i in run.items}
    assert hot == {c for crews in run.clusters.values() for c in crews}
    assert all(i["probability"] >= run.threshold for i in run.items)
    atl = [k for k in run.clusters if "-ATL-ATL-" in k]
    assert atl, run.clusters
    board = run.board()
    assert board["run_id"] == run.run_id and board["items"] == run.items
    assert run.paths.n == 500 and run.elapsed_s < 30


def test_baseline_is_zero_or_one_and_truth_scores(engine, storm_day, forecast):
    day = storm_day.service_date
    det = engine.score(day, engine.deterministic(day, forecast))
    assert {c.p_breach for c in det} <= {0.0, 1.0}
    truth = engine.score(day, engine.from_actual(day, storm_day.actual))
    assert {c.p_breach for c in truth} <= {0.0, 1.0}
    assert sum(c.p_breach for c in truth) > 0


@given(st.floats(min_value=0.0, max_value=120.0))
@settings(max_examples=12, deadline=None)
def test_probability_never_falls_when_delays_grow(shift):
    world_engine = _ENGINE["e"]
    day, q = _ENGINE["day"], _ENGINE["q"]
    base = world_engine.score(day, world_engine.sample(day, q, "mono", n_paths=200))
    worse = q.copy()
    worse[["p10", "p50", "p90"]] += shift
    more = world_engine.score(day, world_engine.sample(day, worse, "mono", n_paths=200))
    for a, b in zip(base, more, strict=True):
        assert b.p_breach >= a.p_breach - 1e-12


_ENGINE: dict = {}


@pytest.fixture(autouse=True, scope="module")
def _share(engine, storm_day):
    _ENGINE.update(e=engine, day=storm_day.service_date, q=storm_day.forecasts)


def test_horizon_choice_and_fallback(engine, storm_day):
    table = engine.table(storm_day.service_date)
    leg = table.leg_ids[0]
    q = pd.DataFrame([{"leg_id": leg, "horizon_min": 120, "p10": 1.0, "p50": 2.0, "p90": 3.0},
                      {"leg_id": leg, "horizon_min": 360, "p10": 7.0, "p50": 8.0, "p90": 9.0},
                      {"leg_id": "unknown", "horizon_min": 120, "p10": 0.0, "p50": 0.0, "p90": 0.0}])
    near = table.sched_dep[0] - 60 * 60
    far = table.sched_dep[0] - 5 * 3600
    assert eng.pick_quantiles(q, table, near)[1][0] == 2.0
    assert eng.pick_quantiles(q, table, far)[1][0] == 8.0
    assert eng.pick_quantiles(q, table, None)[1][0] == 8.0
    p10, p50, p90 = eng.pick_quantiles(q, table, near)
    assert (p50[1], p90[1]) == eng.FALLBACK_QUANTILES[1:]
    empty = eng.quantile_frame({"forecasts": []})
    assert eng.pick_quantiles(empty, table, None)[0][0] == eng.FALLBACK_QUANTILES[0]
    assert eng.quantile_frame(q) is q


def test_day_of_and_groups(engine, storm_day, forecast):
    assert engine.day_of(forecast) == storm_day.service_date
    with pytest.raises(ValueError):
        engine.day_of({"forecasts": [{"leg_id": "nope", "horizon_min": 120, "p10": 0, "p50": 0, "p90": 0}]})
    groups = eng.airport_hour_groups(engine.table(storm_day.service_date))
    assert groups.min() == 0 and len(np.unique(groups)) > 50


def test_no_block_noise_option(risk_world, storm_day, forecast):
    quiet = eng.RiskEngine(risk_world[1], paths=50, block_sd=0.0)
    paths = quiet.sample(storm_day.service_date, forecast, "q")
    assert paths.dep.shape == paths.arr.shape == (50, len(quiet.table(storm_day.service_date)))


def test_clusters_merge_crews_that_share_legs(engine, storm_day):
    table = engine.table(storm_day.service_date)
    a, b = table.leg_ids[0], table.leg_ids[1]
    risks = [eng.CrewRisk("C1", "P1", "ATL", (a,), 0.9, 0.0, {}, a),
             eng.CrewRisk("C2", "P1", "ATL", (a, b), 0.1, 0.5, {}, b),
             eng.CrewRisk("C3", "P2", "ORD", (b,), 0.8, 0.0, {}, b),
             eng.CrewRisk("C4", "P3", "ATL", (b,), 0.1, 0.1, {}, b)]
    out = assign_clusters(risks, 0.3, table, 3, date(2026, 6, 2))
    assert set(out) == {"C1", "C2", "C3"}
    assert out["C1"] == out["C2"] != out["C3"]
    uf = _UnionFind()
    uf.union("b", "a")
    uf.union("c", "b")
    assert uf.find("c") == "a"
