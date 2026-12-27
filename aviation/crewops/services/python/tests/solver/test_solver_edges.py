# Author: Animesh Kumar Dubey
"""Edge paths of the compiler and the ranker: empty seats, crews with no duty today, deadheads that leave too
early, plans that fail re-verification, and how deadheads and quiet plans are described."""

import pytest

from crewops.data import crews as cr
from crewops.solver.compiler import RuleCompiler
from crewops.solver.model import RecoveryModel, Solution
from crewops.solver.ranker import PlanRanker


def _compiler(sc, **kw):
    day = sc.sim.service_date
    return RuleCompiler(sc.engine, day, sc.engine.deterministic(day, sc.forecast), None, **kw)


@pytest.fixture(scope="module")
def plain(scenario):
    comp = _compiler(scenario)
    return comp, comp.compile(scenario.at_risk)


def test_an_empty_seat_is_offered_to_nobody(scenario, monkeypatch):
    comp = _compiler(scenario)
    target = comp.today_pairing(scenario.at_risk[0])
    real = scenario.world.crew_on

    def crew_on(pid):
        seats = real(pid)
        return {k: v for k, v in seats.items() if k != cr.FIRST_OFFICER} if pid == target else seats

    monkeypatch.setattr(scenario.world, "crew_on", crew_on)
    compiled = comp.compile(scenario.at_risk)
    assert cr.FIRST_OFFICER not in compiled.pairings[target].original
    on_target = [o for o in compiled.options if o.pairing_id == target]
    assert on_target and {o.rank for o in on_target} == {cr.CAPTAIN}
    # The model asks for one crew per seat that exists: a plan fills the captain's seat only.
    sol = RecoveryModel(compiled, allow_cancel=True, workers=2).solve(20)
    assert sol.found
    seated = [o for o in sol.options if o.pairing_id == target]
    assert target in sol.cancelled or [o.rank for o in seated] == [cr.CAPTAIN]


def test_a_line_crew_with_no_duty_today_is_not_offered_as_a_swap(scenario, plain):
    _, before = plain
    comp = _compiler(scenario)
    partner = next(pid for pid, sp in before.pairings.items() if not sp.affected)
    captain = before.pairings[partner].original[cr.CAPTAIN]
    del comp._today[captain]  # as if the roster showed no duty for them today
    compiled = comp.compile(scenario.at_risk)
    assert captain in compiled.crews and captain not in compiled.own_pairing
    assert not [o for o in compiled.options if o.crew_id == captain and o.move == "SWAP"]
    assert comp._station(captain) == scenario.world.crews[captain].base


def test_deadheads_that_leave_before_the_call_out_window_are_skipped(scenario, plain):
    comp, _ = plain
    t = comp.table
    reserve = scenario.world.reserves("ATL")[0]
    i = next(i for i in range(len(t)) if t.origin[i] == "ATL" and t.dest[i] != "ATL")
    to, later = str(t.dest[i]), t.sched_arr[i] + 2 * 3600
    assert comp.deadhead_leg(reserve, to, later, "RESERVE") is not None
    late = _compiler(scenario, now_s=float(t.sched_dep.max()) + 1)
    assert late.deadhead_leg(reserve, to, later, "RESERVE") is None


def _solution(compiled, options):
    return Solution("FEASIBLE", 0.0, 0.0, list(options), {pid: "FULL" for pid in compiled.pairings}, [])


def test_a_deadhead_is_listed_and_explained(scenario):
    run = scenario.engine.run(scenario.forecast)
    comp = _compiler(scenario)
    compiled = comp.compile(sorted({c for crews in run.clusters.values() for c in crews}))
    option = next(o for o in compiled.options if o.deadhead_leg and o.variant == "FULL")
    ranker = PlanRanker(compiled, comp, "sc-dh")
    sol = _solution(compiled, [option])
    changes = ranker.changes(sol)
    deadheads = [ch for ch in changes if ch["type"] == "DEADHEAD"]
    assert deadheads == [
        {"type": "DEADHEAD", "crew_id": option.crew_id, "leg_id": option.deadhead_leg, "pairing_id": option.pairing_id}
    ]
    assert any(ch["type"] in ("RESERVE", "SWAP") and ch["pairing_id"] == option.pairing_id for ch in changes)
    text = ranker.explain(sol, changes, 1.0)
    flight = option.deadhead_leg.split("-")[0]
    assert f"{option.crew_id} rides {flight} as a passenger to reach the start of {option.pairing_id}." in text
    assert "keep their pairings" not in text  # nobody affected keeps a pairing in this plan
    assert "Robustness" not in text  # compiled without delay paths


def test_a_plan_with_no_changes_and_no_keepers_says_so(plain):
    comp, compiled = plain
    ranker = PlanRanker(compiled, comp, "sc-quiet")
    text = ranker.explain(_solution(compiled, []), [], 1.0)
    assert text == "No change: every affected crew stays legal on its pairing at the forecast delays."


def test_plans_that_fail_reverification_are_dropped_and_counted(plain, monkeypatch):
    comp, compiled = plain
    ranker = PlanRanker(compiled, comp, "sc-bad", max_plans=1)
    victim = compiled.affected[0]
    real = comp.check_schedule
    monkeypatch.setattr(
        comp, "check_schedule", lambda crew, plans, scope: ["FDP_MAX"] if crew == victim else real(crew, plans, scope)
    )
    sol = ranker.model.solve(10)
    assert sol.found
    assert ranker.verify(sol) == [(victim, ["FDP_MAX"])]
    result = PlanRanker(compiled, comp, "sc-bad", max_plans=1).rank(20)
    assert result.plans == [] and result.status == "NO_LEGAL_PLAN"
    assert result.stats["plans_dropped_by_verification"] >= 1
    assert result.stats["no_good_cuts"] == result.stats["plans_dropped_by_verification"]


def test_timing_skips_a_case_with_no_crews():
    from crewops.solver import timing

    # A storm at a spoke: no crew is based there, so only the largest-cluster case is measured.
    result = timing.measure(seed=7, hub="DCA", peak=0.0, hours=1, repeats=1, paths=100, deadline_s=10, workers=2)
    assert [p["case"] for p in result["problems"]] == ["largest_cluster"]
    assert result["storm"]["hub"] == "DCA" and result["problems"][0]["status"] in ("OPTIMAL", "FEASIBLE")


def test_consumers_without_a_roster_feed_read_only_requests(scenario, fake_redis):
    from crewops.common.bus import MemoryBus
    from crewops.solver import service as ss
    from crewops.solver.worker import InMemoryProvider, SolveWorker

    worker = SolveWorker(
        InMemoryProvider(scenario.engine, scenario.forecast, scenario.sim.service_date),
        MemoryBus(),
        fake_redis,
        paths=0,
    )
    seen = []

    def consume(bootstrap, group, topics, handle, stop, **options):
        seen.append(topics)

    runners = ss.build_consumers(ss.SolveConsumer(worker), {"KAFKA_BOOTSTRAP": "k:9092"}, consume)
    assert [r.topics for r in runners] == [[ss.IN_TOPIC]]
    assert ss.build_consumers(ss.SolveConsumer(worker), {}, consume) == []


def test_default_factory_builds_its_own_redis_client_from_redis_url(monkeypatch):
    import redis

    from crewops.solver import service as ss

    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:1/3")  # nothing listens; the client connects lazily
    monkeypatch.setenv("PATHS", "100")
    app = ss.build_default(None, {})
    client = app.state.worker.redis.client
    assert isinstance(client, redis.Redis)
    assert client.connection_pool.connection_kwargs["port"] == 1
    assert client.connection_pool.connection_kwargs["db"] == 3
