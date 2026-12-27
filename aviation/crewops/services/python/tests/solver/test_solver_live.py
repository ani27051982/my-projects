# Author: Animesh Kumar Dubey
"""The solver as the live path uses it: the forecast's own time as "now", plans that the roster stores can hold, a
request answered once per event, and no plan at all without the stored forecast."""

import json

import pandas as pd
import pytest
from solver_helpers import make_scenario

from crewops.common import contracts
from crewops.common.bus import MemoryBus, envelope
from crewops.solver import service as ss
from crewops.solver.compiler import CALLOUT_S, RuleCompiler
from crewops.solver.model import RecoveryModel, Solution
from crewops.solver.ranker import PlanRanker
from crewops.solver.worker import ROSTER_WAIT_S, InMemoryProvider, SolveContext, SolveWorker

NOW = pd.Timestamp("2026-06-02T21:00:00Z")  # 17:00 in Atlanta: the storm is under way


@pytest.fixture(scope="module")
def sc():
    return make_scenario()


def _request(sc, **over):
    return envelope(
        {
            "scenario_id": "sc-live",
            "cluster_id": "CL-live",
            "crew_ids": sc.at_risk,
            "risk_ids": [f"live-run:{c}:DUTY_BREACH" for c in sc.at_risk],
            "deadline_s": 30,
            "roster_version": 4,
            **over,
        }
    )


def _live_worker(sc, redis, forecast):
    if forecast is not None:
        redis.set("risk:forecast:live-run", json.dumps(forecast))
    worker = SolveWorker(None, MemoryBus(), redis, paths=200, workers=4)
    worker.provider = ss.StoredForecastProvider(sc.engine, worker.redis)
    return worker


def _legs_touched(sc, change):
    """The legs whose crew (or existence) a change alters."""
    world = sc.world
    if change["type"] in ("CANCEL", "DEADHEAD"):
        return [change["leg_id"]]
    pids = [change["pairing_id"], *([change["other_pairing_id"]] if change["type"] == "SWAP" else [])]
    return [leg for p in pids for leg in world.pairings[p].leg_ids]


def test_no_plan_touches_a_leg_that_has_left(sc, fake_redis):
    worker = _live_worker(sc, fake_redis, {**sc.forecast, "occurred_at": NOW.isoformat()})
    ctx = worker.provider.context(_request(sc))
    assert ctx.now_s == NOW.timestamp() and ctx.run_time_s == NOW.timestamp()
    out = worker.handle(_request(sc))
    contracts.validate("recovery.options.v1", out)
    assert out["options"], out
    for option in out["options"]:
        for change in option["changes"]:
            lead = CALLOUT_S.get(change["type"], 0)
            for leg in _legs_touched(sc, change):
                dep = sc.world.leg_objs[leg].dep.timestamp()
                assert dep >= NOW.timestamp() + lead, (option["option_id"], change)


def test_a_late_pairing_offers_only_what_is_still_ahead(sc):
    day = sc.sim.service_date
    comp = RuleCompiler(sc.engine, day, sc.engine.deterministic(day, sc.forecast), None, now_s=NOW.timestamp())
    c = comp.compile(sc.at_risk)
    gone = {leg for leg, x in sc.world.leg_objs.items() if x.dep.timestamp() < NOW.timestamp()}
    assert c.pairings and any(set(sp.variants[0].today) & gone for sp in c.pairings.values())
    for sp in c.pairings.values():
        assert sp.remaining_legs and not set(sp.remaining_legs) & gone
        assert not any(set(v.cancelled) & gone for v in sp.variants)
    # A pairing with nothing left to fly is out of reach.
    last = max(x.arr.timestamp() for x in sc.world.leg_objs.values())
    after = RuleCompiler(sc.engine, day, comp.projected, None, now_s=last).compile(sc.at_risk)
    assert after.pairings == {} and after.options == []


def test_without_a_stored_forecast_or_its_time_there_is_no_plan(sc, fake_redis):
    missing = _live_worker(sc, fake_redis, None)
    out = missing.handle(_request(sc))
    contracts.validate("recovery.options.v1", out)
    assert (out["status"], out["binding_rules"], out["options"]) == ("TIMEOUT_NO_PLAN", ["NO_FORECAST"], [])
    timeless = _live_worker(sc, fake_redis, {k: v for k, v in sc.forecast.items() if k != "occurred_at"})
    out = timeless.handle(_request(sc))
    assert out["binding_rules"] == ["NO_FORECAST"] and out["options"] == []

    class NoClock(InMemoryProvider):
        def context(self, request):
            return SolveContext(self.engine, self.day, self.forecast, self.run_id)

    worker = SolveWorker(NoClock(sc.engine, sc.forecast, sc.sim.service_date), MemoryBus(), paths=50)
    assert worker.handle(_request(sc))["binding_rules"] == ["NO_FORECAST"]


def test_redis_down_gives_no_plan_to_approve(sc):
    class Down:
        def __getattr__(self, name):
            def fail(*args, **kwargs):
                raise ConnectionError("redis down")

            return fail

    worker = _live_worker(sc, Down(), None)
    out = worker.handle(_request(sc))
    assert out["options"] == [] and out["binding_rules"] == ["NO_FORECAST"]


def test_a_roster_copy_that_is_behind_is_waited_for_and_then_gives_no_plan(sc, fake_redis):
    class Copy:
        """A roster copy that reaches the version in time, or not."""

        def __init__(self, reaches):
            self.reaches, self.asked = reaches, []

        def wait_for(self, version, timeout_s):
            self.asked.append((version, timeout_s))
            return self.reaches

    worker = _live_worker(sc, fake_redis, sc.forecast)
    worker.roster = Copy(False)
    out = worker.handle(_request(sc))
    contracts.validate("recovery.options.v1", out)
    assert (out["status"], out["binding_rules"], out["options"]) == ("TIMEOUT_NO_PLAN", ["ROSTER_BEHIND"], [])
    assert out["roster_version"] == 4
    assert worker.roster.asked == [(4, 15.0)], "at most half of the deadline of 30 s"
    worker.handle(_request(sc, deadline_s=600))
    assert worker.roster.asked[-1] == (4, ROSTER_WAIT_S)
    worker.roster = Copy(True)
    assert worker.handle(_request(sc))["options"]


def test_the_live_service_has_no_made_up_day_to_fall_back_to(fake_redis, monkeypatch):
    monkeypatch.setenv("PATHS", "100")

    def idle(bootstrap, group, topics, handle, stop, **options):
        return None

    live = ss.build_default(fake_redis, {"KAFKA_BOOTSTRAP": "k:9092"}, idle)
    assert live.state.worker.provider.fallback is None
    assert live.state.worker.roster is not None
    demo = ss.build_default(fake_redis, {}).state.worker  # without a bus there is no roster feed to wait for
    assert demo.provider.fallback is not None and demo.roster is None


def test_a_new_request_at_the_same_version_is_solved_again_and_a_redelivery_is_not(sc, fake_redis):
    worker = _live_worker(sc, fake_redis, sc.forecast)
    first = _request(sc, event_id="0f8fad5b-d9cb-469f-a165-70867728950e")
    second = _request(sc, event_id="7c9e6679-7425-40de-944b-e07fc1f90ae7")
    a, b = worker.handle(first), worker.handle(second)
    assert a is not None and b is not None
    assert worker.handle(first) is None and worker.handle(second) is None
    assert len(worker.bus.messages["recovery.options.v1"]) == 2
    assert a["roster_version"] == b["roster_version"] == 4
    assert [o["option_id"] for o in a["options"]] == [f"sc-live-v4-0f8fad5b-opt{o['rank']}" for o in a["options"]]
    assert not {o["option_id"] for o in a["options"]} & {o["option_id"] for o in b["options"]}
    odd = worker.handle(_request(sc, event_id="not a uuid"))
    assert odd["options"][0]["option_id"].startswith("sc-live-v4-") and " " not in odd["options"][0]["option_id"]


def _compiled(sc):
    day = sc.sim.service_date
    comp = RuleCompiler(sc.engine, day, sc.engine.deterministic(day, sc.forecast), None)
    return comp, comp.compile(sorted(sc.at_risk))


@pytest.fixture(scope="module")
def whole_day():
    """Every crew at risk at any hub, planned before the day starts: many choices need a deadhead."""
    s = make_scenario()
    run = s.engine.run(s.forecast)
    s.at_risk = sorted({c for crews in run.clusters.values() for c in crews})
    return s, *_compiled(s)


def test_a_deadhead_is_legal_for_both_pilots_of_the_pairing(whole_day):
    """The roster stores a deadhead with the pairing, so the other pilot's duty gets the leg too."""
    sc, comp, c = whole_day
    scope = set(c.pairings)
    broken = []
    for i, o in enumerate(c.options):
        if not o.deadhead_leg:
            continue
        sp, variant = c.pairings[o.pairing_id], c.variant(o.pairing_id, o.variant)
        for j, other in enumerate(c.options):
            if (other.pairing_id, other.variant) != (o.pairing_id, o.variant) or other.rank == o.rank:
                continue
            if other.deadhead_leg is None and comp.check_schedule(
                other.crew_id, comp.schedule_for(sp, variant, o.deadhead_leg), scope
            ):
                broken.append((i, j))
    assert len(broken) > 10

    def possible(i, j):
        model = RecoveryModel(c, workers=4)
        model.model.add(model.x[i] == 1)
        model.model.add(model.x[j] == 1)
        return model.solve(20).found

    assert [pair for pair in broken[:: max(len(broken) // 12, 1)] if possible(*pair)] == []


def test_a_plan_with_a_shared_deadhead_is_verified_for_both_pilots(whole_day):
    sc, comp, c = whole_day
    scope = set(c.pairings)
    for o in c.options:
        if not o.deadhead_leg:
            continue
        mate = next(
            (
                m
                for m in c.options
                if (m.pairing_id, m.variant, m.deadhead_leg) == (o.pairing_id, o.variant, None)
                and m.rank != o.rank
                and comp.check_schedule(
                    m.crew_id,
                    comp.schedule_for(c.pairings[o.pairing_id], c.variant(o.pairing_id, o.variant), o.deadhead_leg),
                    scope,
                )
            ),
            None,
        )
        if mate is not None:
            break
    else:
        pytest.fail("no choice whose deadhead breaks the other pilot's duty")
    sol = Solution("FEASIBLE", 0.0, 0.0, [o, mate], {pid: "FULL" for pid in c.pairings}, [])
    assert mate.crew_id in {crew for crew, _ in PlanRanker(c, comp, "dh").verify(sol)}


def test_a_shared_deadhead_counts_in_the_other_pilots_risk(whole_day):
    """The other pilot's choice was scored without the leg; in the plan the pairing has it, and the chance of a
    breach is then the one with the leg."""
    sc, _, _ = whole_day
    paths = sc.engine.sample(sc.sim.service_date, sc.forecast, "dh", n_paths=300)
    comp = RuleCompiler(
        sc.engine, sc.sim.service_date, sc.engine.deterministic(sc.sim.service_date, sc.forecast), paths
    )
    c = comp.compile(sc.at_risk)
    for o in (o for o in c.options if o.deadhead_leg):
        plans = comp.schedule_for(c.pairings[o.pairing_id], c.variant(o.pairing_id, o.variant), o.deadhead_leg)
        for mate in c.options:
            if (mate.pairing_id, mate.variant, mate.deadhead_leg) != (o.pairing_id, o.variant, None):
                continue
            with_leg = comp.risk(mate.crew_id, o.pairing_id, plans, set(c.pairings))[1]
            if mate.rank != o.rank and (o.fail | mate.fail).mean() != (o.fail | with_leg).mean():
                sol = Solution("FEASIBLE", 0.0, 0.0, [o, mate], {o.pairing_id: o.variant}, [])
                assert PlanRanker(c, comp, "dh").robustness(sol) == pytest.approx(1 - (o.fail | with_leg).mean())
                return
    pytest.fail("no pilot whose risk changes with the other pilot's deadhead")


def test_nobody_takes_over_a_pairing_that_began_on_an_earlier_day(whole_day):
    """An assignment covers the whole pairing in both stores: moving it on day two would move yesterday's flown
    hours to a crew that did not fly them. Such a pairing can be kept, shortened or cancelled."""
    sc, _, c = whole_day
    assert any(sp.today_index > 0 for sp in c.pairings.values())
    for o in c.options:
        if o.move == "KEEP":
            continue
        assert c.pairings[o.pairing_id].today_index == 0
        if o.move == "SWAP":
            assert c.pairings[c.own_pairing[o.crew_id]].today_index == 0


def test_the_reason_for_a_cancelled_pairing_is_the_real_one(whole_day):
    _, comp, c = whole_day
    ranker = PlanRanker(c, comp, "why")
    flyable = next(p for p in c.pairings if any(o.pairing_id == p and o.move == "KEEP" for o in c.options))
    sol = Solution("FEASIBLE", 0.0, 0.0, [], {p: "FULL" for p in c.pairings if p != flyable}, [flyable])
    changes = [ch for ch in ranker.changes(sol) if ch["pairing_id"] == flyable]
    text = ranker.explain(sol, changes, 1.0)
    assert "no legal crew could fly it" not in text and "legal crews exist for it" in text
    stripped = type(c)(**{**c.__dict__, "options": [o for o in c.options if o.pairing_id != flyable], "clashes": []})
    text = PlanRanker(stripped, comp, "why").explain(sol, changes, 1.0)
    assert "no legal crew could fly it" in text
