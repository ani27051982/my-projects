"""Scenario builder and an independent legality check for the solver tests."""

# Author: Animesh Kumar Dubey
from dataclasses import dataclass

import pandas as pd

from crewops.common.rules import Duty
from crewops.data import crews as cr
from crewops.data import network_sim as ns
from crewops.risk.engine import RiskEngine
from crewops.risk.scorer import delayed_duty


@dataclass
class Scenario:
    net: ns.Network
    world: cr.CrewWorld
    sim: ns.SimulatedDay
    engine: RiskEngine
    forecast: dict
    at_risk: list[str]


def make_scenario(
    seed: int = 7, hub: str = "ATL", peak: float = 120.0, n_tails: int = 72, paths: int = 400
) -> Scenario:
    net = ns.build_network(ns.NetworkConfig(seed=seed, days=3, n_tails=n_tails))
    world = cr.build_world(net)
    sim = ns.simulate_day(net, 1, [ns.Storm(hub, 15, 4, peak)])
    engine = RiskEngine(world, paths=paths)
    before = sim.planned["sched_dep"].min() - pd.Timedelta(hours=3)
    forecast = ns.forecast_payload(sim.forecasts, f"sc-{seed}", as_of=before)
    run = engine.run(forecast)
    at_risk = sorted({c for crews in run.clusters.values() for c in crews if world.crews[c].base == hub})
    return Scenario(net, world, sim, engine, forecast, at_risk)


def independent_check(sc: Scenario, compiled, changes: list[dict]) -> list[tuple[str, str, list[str]]]:
    """Apply a plan's changes to the roster from scratch and run RuleSet.check on every duty of every crew
    in scope, at scheduled times and with today's duty at the projected delays. Returns failures."""
    world, day, rules = sc.world, sc.sim.service_date, sc.world.rules
    projected = sc.engine.deterministic(day, sc.forecast)
    table = sc.engine.table(day)
    seats = {pid: dict(sp.original) for pid, sp in compiled.pairings.items()}
    today = {pid: list(world.pairings[pid].duties[world.pairings[pid].dates.index(day)]) for pid in seats}
    future = {pid: list(world.pairings[pid].duties[world.pairings[pid].dates.index(day) + 1 :]) for pid in seats}
    deadhead: dict[str, str] = {}
    swaps = [ch for ch in changes if ch["type"] == "SWAP"]
    for ch in changes:
        if ch["type"] == "RESERVE":
            rank = world.crews[ch["other_crew_id"]].rank
            assert seats[ch["pairing_id"]][rank] == ch["crew_id"]
            seats[ch["pairing_id"]][rank] = ch["other_crew_id"]
        elif ch["type"] == "CANCEL":
            pid = ch["pairing_id"]
            if ch["leg_id"] in today[pid]:
                today[pid].remove(ch["leg_id"])
            else:
                future[pid] = [tuple(x for x in d if x != ch["leg_id"]) for d in future[pid]]
                future[pid] = [d for d in future[pid] if d]
    for ch in swaps:
        rank = world.crews[ch["crew_id"]].rank
        p, q = ch["pairing_id"], ch["other_pairing_id"]
        assert seats[p][rank] == ch["crew_id"] and seats[q][rank] == ch["other_crew_id"]
        seats[p][rank], seats[q][rank] = ch["other_crew_id"], ch["crew_id"]
    for ch in changes:
        if ch["type"] == "DEADHEAD":  # stored with the pairing, so its other pilot gets the leg too
            deadhead[ch["pairing_id"]] = ch["leg_id"]
    flying = {c: pid for pid, s in seats.items() if today[pid] for c in s.values()}
    failures = []
    for crew in compiled.crews:
        before = list(world.history.get(crew, []))
        after = []
        for ref in world.duty_refs(crew):
            if ref.service_date < day:
                before.append(world.duty(ref.leg_ids))
            elif ref.pairing_id not in seats:
                after.append((ref.leg_ids, frozenset(), False))
        if crew in flying:
            pid = flying[crew]
            dh = deadhead.get(pid)
            legs = ((dh,) if dh else ()) + tuple(today[pid])
            after.append((legs, frozenset({dh}) if dh else frozenset(), True))
            after.extend((d, frozenset(), False) for d in future[pid])
        after.sort(key=lambda x: world.leg_objs[x[0][0]].dep)
        hist_plan, hist_proj = list(before), list(before)
        for legs, dh, is_today in after:
            duty: Duty = world.duty(legs, dh)
            codes = set(rules.check(hist_plan, duty).codes)
            proj = duty
            if is_today:
                idx = [table.index[x] for x in legs]
                proj = delayed_duty(
                    rules,
                    [world.leg(x, x in dh) for x in legs],
                    list(projected.dep[0, idx]),
                    list(projected.arr[0, idx]),
                )
            codes |= set(rules.check(hist_proj, proj).codes)
            if codes:
                failures.append((crew, legs[0], sorted(codes)))
            hist_plan.append(duty)
            hist_proj.append(proj)
    return failures
