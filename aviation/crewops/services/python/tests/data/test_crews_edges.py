# Author: Animesh Kumar Dubey
"""Edge paths of the crew builder: rule breaches found by verify, connections too long to reserve, pairings at
their day limit, crews with no legal history, and roster rows for pairings with no days."""

import copy
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from crewops.common.rules import Leg
from crewops.data import crews as cr
from crewops.data import network_sim as ns
from crewops.data import roster_seed as rsd

NY = ZoneInfo("America/New_York")


@pytest.fixture(scope="module")
def net():
    return ns.build_network(ns.NetworkConfig(seed=4, days=2, n_tails=12))


@pytest.fixture(scope="module")
def world(net):
    return cr.build_world(net)


@pytest.fixture
def builder(net, world):
    return cr._Builder(net, world.rules, cr.CrewConfig())


def _chunk(dep, arr, kind="round", taken=False):
    return cr._Chunk("N1", ("A",), kind, dep, arr, taken=taken)


def test_verify_reports_a_rule_breach_that_is_not_an_overlap(world):
    crew = next(c for c, plist in world.rosters.items() if plist)
    first = world.duty(world.duty_refs(crew)[0].leg_ids)
    # A duty that ends 3 hours before the first planned report: no overlap, but far too little rest.
    late = Leg(first.report - timedelta(hours=6), first.report - timedelta(hours=3), False, "LATE")
    broken = copy.copy(world)
    broken.history = {**world.history, crew: [world.rules.duty([late])]}
    found = [f for f in cr.verify(broken) if f[0] == crew]
    assert found and found[0][1] == world.duty_refs(crew)[0].pairing_id
    assert "MIN_REST" in found[0][2] and found[0][2] != ["OVERLAP"]


def test_reserved_needs_a_free_next_chunk_within_the_connection_limit(builder):
    t0 = datetime(2026, 1, 5, 8, 0, tzinfo=NY)
    last = _chunk(t0, t0 + timedelta(hours=2))
    od = cr._OpenDuty("P-1", ["A"], 0.0, last)
    assert builder.reserved(od) is False  # no next chunk
    last.next = _chunk(t0 + timedelta(hours=3), t0 + timedelta(hours=5), taken=True)
    assert builder.reserved(od) is False  # next chunk already taken
    gap = builder.config.max_connect + 1
    last.next = _chunk(t0 + timedelta(hours=2, minutes=gap), t0 + timedelta(hours=6))
    assert builder.reserved(od) is False  # connection longer than max_connect


def test_pick_resting_skips_pairings_at_their_day_limit(builder):
    report_day = datetime(2026, 1, 9, 10, 0, tzinfo=NY)
    rested = report_day - timedelta(days=1)
    full = cr.Pairing("P-FULL", "ATL", duties=[("a",), ("b",), ("c",)])  # 3 days; one more reaches the limit
    short = cr.Pairing("P-SHORT", "ATL", duties=[("d",)])
    builder.pairings.update({"P-FULL": full, "P-SHORT": short})
    builder.release.update({"P-FULL": rested - timedelta(hours=1), "P-SHORT": rested})
    overnight = _chunk(report_day, report_day + timedelta(hours=3), kind="overnight")
    candidates = ["P-FULL", "P-SHORT"]
    assert builder.pick_resting(candidates, overnight) == "P-SHORT"
    assert candidates == ["P-FULL"]
    assert builder.pick_resting(candidates, overnight) is None  # only the full one is left
    round_trip = _chunk(report_day, report_day + timedelta(hours=3), kind="round")
    assert builder.pick_resting(candidates, round_trip) == "P-FULL"  # a day trip adds no overnight


def test_a_crew_without_any_legal_history_starts_with_none(net, world, monkeypatch):
    monkeypatch.setattr(cr._Builder, "legal_for", lambda self, hist, duties: False)
    built = cr.build_world(net, world.rules)
    line_crews = [c for c, m in built.crews.items() if not m.is_reserve]
    assert line_crews
    assert all(built.history[c] == [] for c in line_crews)
    # Every pairing still gets a captain and a first officer, each a new crew member.
    assert all(set(built.crew_on(pid)) == set(cr.RANKS) for pid in built.pairings)
    assert len(line_crews) == 2 * len(built.pairings)


def test_seed_rows_leave_out_pairings_without_days(world):
    patched = copy.copy(world)
    patched.pairings = {**world.pairings, "P-EMPTY": cr.Pairing("P-EMPTY", "ATL")}
    crew = next(c for c, plist in world.rosters.items() if plist)
    patched.rosters = {**world.rosters, crew: [*world.rosters[crew], "P-EMPTY"]}
    rows = rsd.seed_rows(patched)
    assert "P-EMPTY" not in {p[0] for p in rows.pairings}
    assert all(a[1] != "P-EMPTY" for a in rows.assignments)
    planned = [a for a in rows.assignments if not a[1].startswith("H-")]  # the rest is flown history
    assert len(planned) == sum(len(v) for v in world.rosters.values())
