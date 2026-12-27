# Author: Animesh Kumar Dubey
"""roster.changed.v1 applied to the crew world the risk engine and the solver plan with."""

from __future__ import annotations

import copy
import threading

import pytest

from crewops.common.bus import envelope
from crewops.data import crews as cr
from crewops.data import network_sim as ns
from crewops.data import roster_sync as rsy


class Engine:
    def __init__(self, world):
        self.world = world
        self._specs = {"cached": ["spec"]}


@pytest.fixture(scope="module")
def base_world():
    return cr.build_world(ns.build_network(ns.NetworkConfig(seed=7, days=3)))


@pytest.fixture
def world(base_world):
    return copy.deepcopy(base_world)


def _two_flyers(world):
    """Two crews of the same rank on different pairings, and a reserve of that rank."""
    pid, other_pid = sorted(world.pairings)[:2]
    crew = world.crew_on(pid)[cr.CAPTAIN]
    other = world.crew_on(other_pid)[cr.CAPTAIN]
    reserve = world.reserves(rank=cr.CAPTAIN)[0]
    return pid, other_pid, crew, other, reserve


def test_reserve_and_swap(world):
    pid, other_pid, crew, other, reserve = _two_flyers(world)
    assert rsy.apply_change(
        world,
        {"type": "SWAP", "crew_id": crew, "pairing_id": pid, "other_crew_id": other, "other_pairing_id": other_pid},
    ) == {crew, other}
    assert world.crew_on(pid)[cr.CAPTAIN] == other and world.crew_on(other_pid)[cr.CAPTAIN] == crew
    assert rsy.apply_change(
        world, {"type": "RESERVE", "crew_id": other, "pairing_id": pid, "other_crew_id": reserve}
    ) == {other, reserve}
    assert world.crew_on(pid)[cr.CAPTAIN] == reserve and pid not in world.rosters[other]
    with pytest.raises(ValueError, match="does not hold"):
        rsy.apply_change(world, {"type": "RESERVE", "crew_id": other, "pairing_id": pid, "other_crew_id": reserve})
    with pytest.raises(ValueError, match="unknown roster change"):
        rsy.apply_change(world, {"type": "MOVE"})


def test_cancel_and_deadhead(world):
    pid = next(p for p, v in sorted(world.pairings.items()) if len(v.duties[0]) >= 2)
    pairing = world.pairings[pid]
    first_duty = pairing.duties[0]
    leg = first_duty[0]
    crews = set(world.crew_on(pid).values())
    assert rsy.apply_change(world, {"type": "CANCEL", "pairing_id": pid, "leg_id": leg}) == crews
    assert leg not in pairing.leg_ids and pairing.duties[0] == first_duty[1:]
    # The cancelled leg comes back as a deadhead on the same day, in time order.
    crew = sorted(crews)[0]
    assert rsy.apply_change(world, {"type": "DEADHEAD", "pairing_id": pid, "leg_id": leg, "crew_id": crew}) == {crew}
    assert pairing.duties[0] == first_duty and leg in pairing.deadhead
    # A deadhead on a day the pairing does not fly adds a duty of its own; a one-leg duty cancelled disappears.
    day_legs = world.legs[~world.legs["service_date"].isin(pairing.dates)]
    extra = str(day_legs.iloc[0]["leg_id"])
    assert rsy.apply_change(world, {"type": "DEADHEAD", "pairing_id": pid, "leg_id": extra}) == crews
    assert (extra,) in pairing.duties and len(pairing.duties) == len(pairing.dates)
    rsy.apply_change(world, {"type": "CANCEL", "pairing_id": pid, "leg_id": extra})
    assert (extra,) not in pairing.duties and len(pairing.duties) == len(pairing.dates)


def test_sync_applies_each_option_once_and_drops_cached_specs(world):
    pid, _, crew, _, reserve = _two_flyers(world)
    engine = Engine(world)
    sync = rsy.RosterSync(engine)
    assert rsy.engine_lock(engine) is sync.lock
    event = envelope(
        {
            "option_id": "opt-1",
            "roster_version": 2,
            "crew_ids": [crew, reserve],
            "changes": [{"type": "RESERVE", "crew_id": crew, "pairing_id": pid, "other_crew_id": reserve}],
        }
    )
    assert sync.handle("roster.changed.v1", event) == {crew, reserve}
    assert engine._specs == {} and sync.status() == {"roster_version": 2, "options_applied": 1}
    assert sync.handle("roster.changed.v1", event) == set()  # redelivered: nothing to do
    bad = envelope(
        {
            "option_id": "opt-2",
            "roster_version": 3,
            "crew_ids": [crew],
            "changes": [{"type": "RESERVE", "crew_id": crew, "pairing_id": pid, "other_crew_id": reserve}],
        }
    )
    engine._specs["again"] = 1
    with pytest.raises(ValueError):
        sync.handle("roster.changed.v1", bad)
    assert engine._specs == {} and sync.status()["options_applied"] == 1
    with pytest.raises(Exception, match="required"):
        sync.handle("roster.changed.v1", {"option_id": "x"})


def test_risk_engine_sees_the_new_roster(world):
    from crewops.risk.engine import RiskEngine

    engine = RiskEngine(world, paths=50)
    day = world.start
    before = {s.crew_id for s in engine.specs(day)}
    ref = next(r for r in world.duties_on(day))
    reserve = world.reserves(base=world.crews[ref.crew_id].base, rank=world.crews[ref.crew_id].rank)[0]
    rsy.RosterSync(engine).handle(
        "roster.changed.v1",
        envelope(
            {
                "option_id": "opt-r",
                "roster_version": 2,
                "crew_ids": [ref.crew_id, reserve],
                "changes": [
                    {"type": "RESERVE", "crew_id": ref.crew_id, "pairing_id": ref.pairing_id, "other_crew_id": reserve}
                ],
            }
        ),
    )
    after = {s.crew_id for s in engine.specs(day)}
    assert reserve in after and reserve not in before


def test_sync_works_for_an_engine_without_cached_specs(world):
    class Bare:
        def __init__(self, world):
            self.world = world

    pid, _, crew, _, reserve = _two_flyers(world)
    engine = Bare(world)
    sync = rsy.RosterSync(engine)
    event = envelope(
        {
            "option_id": "opt-bare",
            "roster_version": 5,
            "crew_ids": [crew, reserve],
            "changes": [{"type": "RESERVE", "crew_id": crew, "pairing_id": pid, "other_crew_id": reserve}],
        }
    )
    assert sync.handle("roster.changed.v1", event) == {crew, reserve}
    assert not hasattr(engine, "_specs") and sync.status() == {"roster_version": 5, "options_applied": 1}
    assert reserve in engine.world.crew_on(pid).values()


def _change(version, option, *changes):
    return envelope({"option_id": option, "roster_version": version, "crew_ids": ["x"], "changes": list(changes)})


def _state(world):
    return (
        {c: sorted(p) for c, p in world.rosters.items() if p},
        {k: (p.duties, p.dates, p.deadhead) for k, p in world.pairings.items()},
    )


def _three_changes(world):
    """Version 2 gives a pairing to a reserve, 3 moves it on from that reserve, 4 cancels its first leg."""
    pid, _, crew, _, reserve = _two_flyers(world)
    second = next(r for r in world.reserves(rank=cr.CAPTAIN) if r != reserve)
    leg = world.pairings[pid].leg_ids[0]
    return [
        _change(2, "o2", {"type": "RESERVE", "crew_id": crew, "pairing_id": pid, "other_crew_id": reserve}),
        _change(3, "o3", {"type": "RESERVE", "crew_id": reserve, "pairing_id": pid, "other_crew_id": second}),
        _change(4, "o4", {"type": "CANCEL", "pairing_id": pid, "leg_id": leg}),
    ]


@pytest.mark.parametrize("order", [(1, 0, 2), (2, 1, 0), (1, 2, 0), (0, 2, 1, 1, 0), (2, 0, 2, 1)])
def test_changes_in_any_order_end_in_the_same_world(base_world, order):
    expected, world = copy.deepcopy(base_world), copy.deepcopy(base_world)
    events = _three_changes(base_world)
    in_order = rsy.RosterSync(Engine(expected))
    for event in events:
        in_order.handle("roster.changed.v1", event)
    sync, versions = rsy.RosterSync(Engine(world)), []
    for k in order:
        sync.handle("roster.changed.v1", events[k])
        versions.append(sync.roster_version or 0)
    assert _state(world) == _state(expected) != _state(base_world)
    assert versions == sorted(versions) and sync.status() == {"roster_version": 4, "options_applied": 3}


def test_a_change_that_needs_a_missing_one_waits_for_it(world):
    second, third, _ = _three_changes(world)
    before = _state(world)
    sync = rsy.RosterSync(Engine(world))
    assert sync.handle("roster.changed.v1", third) == set()  # nothing half applied, nothing dead-lettered
    assert _state(world) == before
    assert sync.status() == {"roster_version": None, "options_applied": 0, "waiting": 1}
    sync.handle("roster.changed.v1", second)
    assert sync.status() == {"roster_version": 3, "options_applied": 2}


def test_a_gap_does_not_hold_back_a_change_that_can_be_applied(world):
    fourth = _three_changes(world)[2]
    sync = rsy.RosterSync(Engine(world))
    assert sync.handle("roster.changed.v1", fourth)
    assert sync.status() == {"roster_version": 4, "options_applied": 1}


def test_a_late_change_that_does_not_fit_takes_no_other_change_with_it(world):
    second, third, fourth = _three_changes(world)
    engine = Engine(world)
    sync = rsy.RosterSync(engine)
    sync.handle("roster.changed.v1", second)
    sync.handle("roster.changed.v1", fourth)
    before = _state(world)
    misfit = _change(3, "o3-bad", {**third["changes"][0], "crew_id": "C-nobody"})
    with pytest.raises(ValueError, match="does not hold"):
        sync.handle("roster.changed.v1", misfit)
    assert _state(world) == before
    assert sync.status() == {"roster_version": 4, "options_applied": 2}


def test_waiting_for_a_version(world):
    second = _three_changes(world)[0]
    sync = rsy.RosterSync(Engine(world))
    assert sync.wait_for(1, 0), "the first roster is version 1; no change is needed for it"
    assert not sync.wait_for(2, 0.01)
    arrives = threading.Timer(0.1, sync.handle, ("roster.changed.v1", second))
    arrives.start()
    assert sync.wait_for(2, 10)
    arrives.join()
    assert not sync.wait_for(3, 0)
