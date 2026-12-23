"""Tests for the rule compiler, the CP-SAT model and the plan ranker."""

# Author: Animesh Kumar Dubey
from collections import Counter

import numpy as np
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from solver_helpers import independent_check, make_scenario

from crewops.solver.compiler import POSITION, RuleCompiler
from crewops.solver.model import RecoveryModel
from crewops.solver.ranker import PlanRanker


def _compile(sc, crew_ids, paths=300, **kw):
    day = sc.sim.service_date
    proj = sc.engine.deterministic(day, sc.forecast)
    mc = sc.engine.sample(day, sc.forecast, "solve", n_paths=paths) if paths else None
    comp = RuleCompiler(sc.engine, day, proj, mc, **kw)
    return comp, comp.compile(crew_ids)


@pytest.fixture(scope="module")
def compiled(scenario):
    return _compile(scenario, scenario.at_risk)


def test_storm_puts_a_realistic_number_of_crews_at_risk(scenario):
    assert 10 <= len(scenario.at_risk) <= 40


def test_compiler_offers_only_legal_choices(scenario, compiled):
    comp, c = compiled
    assert c.options and c.pairings and c.checks > 0
    assert sum(sp.affected for sp in c.pairings.values()) >= 5
    scope = set(c.pairings)
    for o in c.options[::7]:
        sp = c.pairings[o.pairing_id]
        plans = comp.schedule_for(sp, c.variant(o.pairing_id, o.variant), o.deadhead_leg)
        assert comp.check_schedule(o.crew_id, plans, scope) == []
        assert 0.0 <= o.breach_prob <= 1.0 and o.fail is not None and o.fail.shape == (300,)
        assert o.rank == scenario.world.crews[o.crew_id].rank
    moves = Counter(o.move for o in c.options)
    assert moves["KEEP"] and moves["RESERVE"] and moves["SWAP"]
    assert c.original_codes, "the storm should make some original duties illegal at projected delays"
    assert any(len(sp.variants) > 1 for sp in c.pairings.values())


def test_plans_are_distinct_legal_and_explained(scenario, compiled):
    comp, c = compiled
    ranker = PlanRanker(c, comp, "sc-1", max_plans=3)
    result = ranker.rank(30)
    assert result.status in ("OPTIMAL", "FEASIBLE") and result.plans
    assert result.proven_optimal == (result.status == "OPTIMAL")
    assert result.binding_rules and result.stats["plans_dropped_by_verification"] == 0
    signatures = set()
    for plan in result.plans:
        assert independent_check(scenario, c, plan.changes) == []
        assert ranker.verify(plan.solution) == []
        assert 0.0 <= plan.robustness <= 1.0 and plan.explanation
        assert "Robustness" in plan.explanation
        sig = frozenset(
            (
                ch["type"],
                ch.get("pairing_id"),
                ch.get("leg_id"),
                ch.get("other_pairing_id"),
                scenario.world.crews[ch["crew_id"]].rank if ch.get("crew_id") else None,
            )
            for ch in plan.changes
        )
        signatures.add(sig)
        opt = plan.to_option()
        assert opt["rank"] == plan.rank and opt["changes"] == plan.changes
        for o in plan.solution.options:
            if o.move == "SWAP":
                partner = c.pairings[o.pairing_id].original[o.rank]
                assert any(
                    p.crew_id == partner and p.pairing_id == c.own_pairing[o.crew_id] for p in plan.solution.options
                )
    assert len(signatures) == len(result.plans)
    costs = [p.cost for p in result.plans]
    assert costs == sorted(costs)


def test_reserve_deadheads_to_a_spoke(scenario, compiled):
    comp, c = compiled
    world = scenario.world
    t = comp.table
    reserve = world.reserves("ATL")[0]
    out = [i for i in range(len(t)) if t.origin[i] == "ATL" and t.dest[i] != "ATL"]
    i = out[0]
    later = t.sched_arr[i] + 2 * 3600
    leg = comp.deadhead_leg(reserve, str(t.dest[i]), later, "RESERVE")
    assert leg is not None and t.origin[t.index[leg]] == "ATL"
    assert comp.deadhead_leg(reserve, str(t.dest[i]), t.sched_dep[i], "RESERVE") in (None, *t.leg_ids)
    assert comp.deadhead_leg(reserve, "NOWHERE", later, "RESERVE") is None


def test_no_legal_plan_and_timeout(scenario, compiled):
    comp, c = compiled
    target = next(pid for pid, sp in c.pairings.items() if sp.affected)
    stripped = type(c)(**{**c.__dict__, "options": [o for o in c.options if o.pairing_id != target]})
    stripped.rejected[target]["FDP_MAX"] += 5
    ranker = PlanRanker(stripped, comp, "sc-x", allow_cancel=False)
    res = ranker.rank(10)
    assert res.status == "NO_LEGAL_PLAN" and not res.plans and res.binding_rules
    assert POSITION not in res.binding_rules
    assert PlanRanker(c, comp, "sc-t").rank(0.0).status == "TIMEOUT_NO_PLAN"


def test_now_limits_who_can_move(scenario):
    first = min(
        scenario.world.leg_objs[r.leg_ids[0]].dep.timestamp()
        for r in scenario.world.duties_on(scenario.sim.service_date)
    )
    comp, c = _compile(scenario, scenario.at_risk, paths=0, now_s=first + 6 * 3600)
    late, early = c.options, _compile(scenario, scenario.at_risk, paths=0)[1].options
    assert len(late) < len(early)
    assert all(o.fail is None and o.breach_prob == 0 for o in late)
    ranker = PlanRanker(c, comp, "sc-now")
    res = ranker.rank(20)
    assert res.plans and all(independent_check(scenario, c, p.changes) == [] for p in res.plans)
    assert ranker.robustness(res.plans[0].solution) == 1.0


def test_model_size_and_cuts(compiled):
    _, c = compiled
    model = RecoveryModel(c, allow_cancel=True, workers=2)
    sol = model.solve(20)
    assert sol.found and sol.objective >= 0
    model.add_no_good(sol)
    assert model.cuts == 1 and model.size()["choices"] == len(c.options)
    again = model.solve(20)
    assert again.found and again.objective >= sol.objective - 1e-6


@given(
    seed=st.integers(min_value=1, max_value=10_000),
    peak=st.floats(min_value=60, max_value=180),
    hub=st.sampled_from(["ATL", "ORD", "DFW"]),
)
@settings(max_examples=5, deadline=None, suppress_health_check=[HealthCheck.too_slow])
def test_property_every_returned_plan_is_legal(seed, peak, hub):
    sc = make_scenario(seed=seed, hub=hub, peak=peak, n_tails=30, paths=100)
    crews = (
        sc.at_risk
        or [r.crew_id for r in sc.world.duties_on(sc.sim.service_date) if sc.world.crews[r.crew_id].base == hub][:4]
    )
    comp, c = _compile(sc, crews, paths=100)
    res = PlanRanker(c, comp, "prop", workers=2).rank(20)
    assert res.status in ("OPTIMAL", "FEASIBLE")
    for plan in res.plans:
        assert independent_check(sc, c, plan.changes) == []
        assert np.isfinite(plan.cost)
