# Author: Animesh Kumar Dubey
"""`crewops roster seed`: the simulated roster as rows for roster-service, written once (or replaced)."""

from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from crewops import cli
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
    assert counts["crews"] == len(world.crews) and counts["legs"] == len(world.legs)
    assert counts["pairings"] == len(world.pairings)
    assert counts["pairing_legs"] == sum(len(p.leg_ids) for p in world.pairings.values())
    assert {a[2] for a in rows.assignments} == {4}
    assert len(rows.assignments) == sum(len(v) for v in world.rosters.values())
    hubs = {a[0] for a in rows.airports if a[6]}
    assert hubs == {"ATL", "ORD", "DFW"} and all(a[3] for a in rows.airports)
    reserves = [c for c in rows.crews if c[3]]
    assert reserves and all(c[0] not in {a[0] for a in rows.assignments} for c in reserves)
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
