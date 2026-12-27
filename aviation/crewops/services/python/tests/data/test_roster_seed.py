# Author: Animesh Kumar Dubey
"""`crewops roster seed`: the simulated roster as rows for roster-service, written once (or replaced)."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from typer.testing import CliRunner

from crewops import cli
from crewops.common.rules import Leg
from crewops.data import crews as cr
from crewops.data import network_sim as ns
from crewops.data import roster_seed as rsd


class FakeCursor:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.db.statements.append((" ".join(sql.split()), params))

    def executemany(self, sql, rows):
        self.db.many[" ".join(sql.split()).split(" (")[0]] = list(rows)

    def fetchone(self):
        return (self.db.existing,)


class FakeConnection:
    def __init__(self, existing=0):
        self.existing = existing
        self.statements, self.many = [], {}
        self.committed = self.rolled_back = False

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture(scope="module")
def world():
    return cr.build_world(ns.build_network(ns.NetworkConfig(seed=7, days=3)))


def test_rows_match_the_world_the_risk_engine_uses(world):
    rows = rsd.seed_rows(world, version=4)
    counts = rows.counts()
    past = [d for duties in world.history.values() for d in duties]
    past_legs = sum(len(d.legs) for d in past)
    assert counts["crews"] == len(world.crews) and counts["legs"] == len(world.legs) + past_legs
    assert counts["pairings"] == len(world.pairings) + len(past)
    assert counts["pairing_legs"] == sum(len(p.leg_ids) for p in world.pairings.values()) + past_legs
    assert {a[2] for a in rows.assignments} == {4}
    planned = [a for a in rows.assignments if a[1] in world.pairings]
    assert len(planned) == sum(len(v) for v in world.rosters.values())
    hubs = {a[0] for a in rows.airports if a[6]}
    assert hubs == {"ATL", "ORD", "DFW"} and all(a[3] for a in rows.airports)
    reserves = [c for c in rows.crews if c[3]]
    assert reserves and all(c[0] not in {a[0] for a in planned} for c in reserves)
    leg_ids = {leg[0] for leg in rows.legs}
    assert all(pl[2] in leg_ids for pl in rows.pairing_legs)


def test_write_once_then_only_with_reset(world):
    rows = rsd.seed_rows(world)
    conn = FakeConnection()
    out = rsd.write(conn, rows, version=1)
    assert out["seeded"] is True and out["crews"] == len(world.crews) and conn.committed
    assert [s for s, _ in conn.statements if s.startswith("DELETE")] == [
        f"DELETE FROM {t}" for t in rsd.TABLES_IN_DELETE_ORDER
    ]
    assert conn.many["INSERT INTO roster.assignment"] == rows.assignments
    assert conn.statements[-1][1] == (1,)
    busy = FakeConnection(existing=10)
    skipped = rsd.write(busy, rows)
    assert skipped["seeded"] is False and "--reset" in skipped["reason"] and busy.rolled_back
    assert rsd.write(FakeConnection(existing=10), rows, reset=True)["seeded"] is True


def test_seed_and_the_cli(monkeypatch):
    conns = []

    def connect(dsn):
        conns.append(dsn)
        return FakeConnection()

    out = rsd.seed("postgresql://x/crewops", seed=7, version=2, connect=connect)
    assert out["seeded"] and out["roster_version"] == 2 and conns == ["postgresql://x/crewops"]
    monkeypatch.setattr(rsd, "seed", lambda dsn, seed, version, reset: {"dsn": dsn, "seed": seed, "reset": reset})
    result = CliRunner().invoke(cli.app, ["roster", "seed", "--dsn", "postgresql://y/db", "--reset"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {"dsn": "postgresql://y/db", "seed": 7, "reset": True}


def _duties_as_roster_service_reads_them(world, rows, crew_id):
    """One duty per history pairing, one per day of a flown pairing (roster-service splits at gaps of 8 hours)."""
    times = {leg[0]: (leg[5], leg[6]) for leg in rows.legs}
    held = {a[1] for a in rows.assignments if a[0] == crew_id}
    out = []
    for pid in held:
        legs = sorted(
            (Leg(*times[pl[2]], pl[3], pl[2]) for pl in rows.pairing_legs if pl[0] == pid), key=lambda x: x.dep
        )
        duty = [legs[0]]
        for leg in legs[1:]:
            if leg.dep - duty[-1].arr >= timedelta(hours=8):
                out.append(world.rules.duty(duty))
                duty = []
            duty.append(leg)
        out.append(world.rules.duty(duty))
    return sorted(out, key=lambda d: d.report)


def test_the_seed_carries_each_crews_28_days_of_history(world):
    """roster-service checks the 168 h and 672 h limits on what the seed gives it, so it needs the past duties."""
    rows = rsd.seed_rows(world)
    crew_id = max(world.history, key=lambda c: sum(d.fdp_hours for d in world.history[c][-5:]))
    history = world.history[crew_id]
    assert len(history) > 5
    got = _duties_as_roster_service_reads_them(world, rows, crew_id)
    want = sorted([*history, *world.planned_duties(crew_id)], key=lambda d: d.report)
    assert [(d.report, d.last_arr) for d in got] == [(d.report, d.last_arr) for d in want]
    assert sum(d.flight_hours for d in got) == pytest.approx(sum(d.flight_hours for d in want))
    # A duty the week has no room for is refused with the seeded history, as in the Python check.
    past = [d for d in got if d.report < history[-1].release]
    room = 60 - sum(d.fdp_hours_within(history[-1].release.timestamp() - 5 * 86400, 1e12) for d in past)
    start = history[-1].release + timedelta(hours=11)
    long_day = world.rules.duty([Leg(start, start + timedelta(hours=max(room, 1) + 1))])
    assert "FDP_168H" in world.rules.check(past, long_day).codes


def test_history_rows_fit_the_tables(world):
    rows = rsd.seed_rows(world, version=3)
    airports, legs = {a[0] for a in rows.airports}, {leg[0] for leg in rows.legs}
    past = [p for p in rows.pairings if p[0].startswith("H-")]
    assert len(past) == sum(len(h) for h in world.history.values()) and max(p[1] for p in past) < world.start
    assert len(legs) == len(rows.legs) and len({p[0] for p in rows.pairings}) == len(rows.pairings)
    assert all(leg[3] in airports and leg[4] in airports for leg in rows.legs)
    assert all(pl[2] in legs for pl in rows.pairing_legs) and {a[2] for a in rows.assignments} == {3}
