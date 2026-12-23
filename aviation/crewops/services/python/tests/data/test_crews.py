"""Tests for synthetic pairings, crew members and histories."""
# Author: Animesh Kumar Dubey
import copy
import json

import pytest

from crewops.common.paths import rules_dir
from crewops.common.rules import RuleSet
from crewops.data import crews as cr
from crewops.data import network_sim as ns


@pytest.fixture(scope="module")
def world():
    net = ns.build_network(ns.NetworkConfig(seed=5, days=4))
    return cr.build_world(net)


def test_every_duty_is_legal(world):
    assert cr.verify(world) == []
    for crew_id, hist in world.history.items():
        for i, duty in enumerate(hist):
            assert world.rules.check(hist[:i], duty).legal, crew_id


def test_pairings_cover_every_leg_once_and_start_and_end_at_a_hub(world):
    legs = [leg for p in world.pairings.values() for leg in p.leg_ids]
    assert sorted(legs) == sorted(world.legs["leg_id"])
    info = world.legs.set_index("leg_id")
    for p in world.pairings.values():
        assert 1 <= p.days <= 4 and p.base in world.hubs
        assert len(p.dates) == p.days and p.dates == sorted(p.dates)
        assert info.at[p.duties[0][0], "origin"] == p.base
        if p.complete:
            assert info.at[p.duties[-1][-1], "dest"] == p.base
    lengths = {p.days for p in world.pairings.values()}
    assert lengths >= {1, 2, 3}


def test_crews_ranks_and_reserves(world):
    for pid in world.pairings:
        on = world.crew_on(pid)
        assert set(on) == set(cr.RANKS)
        assert all(world.crews[c].base == world.pairings[pid].base for c in on.values())
    reserves = world.reserves()
    share = len(reserves) / len(world.crews)
    assert 0.08 <= share <= 0.2
    assert all(world.crews[r].is_reserve and not world.rosters[r] for r in reserves)
    assert set(world.reserves("ATL", cr.CAPTAIN)) <= set(world.reserves("ATL"))
    s = cr.summary(world)
    assert s["reserves"] == len(reserves) and s["duties"] == sum(p.days for p in world.pairings.values())


def test_some_duties_change_aircraft_and_histories_matter(world):
    info = world.legs.set_index("leg_id")
    day = world.start.replace(day=world.start.day + 1)
    refs = world.duties_on(day)
    assert len({r.crew_id for r in refs}) == len(refs)
    switches = sum(len(set(info.loc[list(r.leg_ids), "tail_no"])) > 1 for r in refs)
    assert switches > 0
    loaded = [c for c, h in world.history.items() if sum(d.fdp_hours for d in h[-7:]) > 40]
    assert loaded
    refs_one = world.duty_refs(refs[0].crew_id)
    assert [world.leg_objs[r.leg_ids[0]].dep for r in refs_one] == sorted(world.leg_objs[r.leg_ids[0]].dep
                                                                          for r in refs_one)
    duties = world.planned_duties(refs[0].crew_id)
    assert len(duties) == len(refs_one)
    leg = world.leg(refs[0].leg_ids[0], deadhead=True)
    assert leg.deadhead and world.leg(refs[0].leg_ids[0]).deadhead is False


def test_verify_reports_overlaps_and_breaches(world):
    broken = copy.copy(world)
    broken.history = dict(world.history)
    crew = next(c for c, plist in world.rosters.items() if plist)
    first = world.duty_refs(crew)[0]
    duty = world.duty(first.leg_ids)
    broken.history[crew] = [*world.history[crew], duty]
    codes = {tuple(f[2]) for f in cr.verify(broken) if f[0] == crew}
    assert ("OVERLAP",) in codes


def test_unflyable_chunks_raise():
    body = json.loads((rules_dir() / "part117.json").read_text())
    for rule in body["rules"]:
        if rule["type"] == "fdp_max_table":
            for band in rule["bands"]:
                band["hours"] = [1] * 7
    tiny = RuleSet.from_dict(body)
    net = ns.build_network(ns.NetworkConfig(seed=2, days=1, n_tails=3))
    with pytest.raises(ValueError, match="cannot be flown"):
        cr.build_world(net, tiny)
