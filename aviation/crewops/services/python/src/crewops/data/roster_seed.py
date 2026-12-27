"""Writes the simulated airline's roster into PostgreSQL, so roster-service holds the same crews, pairings and
assignments that the risk engine and the solver plan with (both build the world from SIM_SEED with three days).

    crewops roster seed                 # once, after roster-service has created its schema (Flyway)
    crewops roster seed --reset         # replace a roster that is already there

Rows written: network.airport and network.flight_leg (the legs roster-service reads for duty times), and
roster.crew_member, roster.pairing, roster.pairing_leg and roster.assignment at roster version `version`.
Each crew's 28 days of past duties go in too, one pairing per duty (H-<crew>-<nn>, legs from the base to the base),
because roster-service checks the 168 h and 672 h limits on what it finds in these tables.
Without --reset an already seeded roster is left alone, so the command is safe to run again.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC
from typing import Any

from crewops.data import airports
from crewops.data.crews import CrewWorld
from crewops.data.network_sim import HUBS, min_turn

HISTORY = "HISTORY"  # tail and flight number of the legs of past duties; the simulator gives them times only

TABLES_IN_DELETE_ORDER = (
    "roster.assignment",
    "roster.pairing_leg",
    "roster.pairing",
    "roster.crew_member",
    "roster.applied_option",
)


@dataclass
class SeedRows:
    airports: list[tuple[Any, ...]] = field(default_factory=list)
    legs: list[tuple[Any, ...]] = field(default_factory=list)
    crews: list[tuple[Any, ...]] = field(default_factory=list)
    pairings: list[tuple[Any, ...]] = field(default_factory=list)
    pairing_legs: list[tuple[Any, ...]] = field(default_factory=list)
    assignments: list[tuple[Any, ...]] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        return {
            name: len(getattr(self, name))
            for name in ("airports", "legs", "crews", "pairings", "pairing_legs", "assignments")
        }


def seed_rows(world: CrewWorld, version: int = 1) -> SeedRows:
    rows = SeedRows()
    legs = world.legs
    codes = sorted(set(legs["origin"]) | set(legs["dest"]))
    for code in codes:
        info = airports.info(code)
        rows.airports.append(
            (
                code,
                info.get("icao") or None,
                info.get("name") or code,
                info["tz"],
                info.get("lat"),
                info.get("lon"),
                code in HUBS,
                min_turn(code),
            )
        )
    for r in legs.itertuples(index=False):
        rows.legs.append(
            (
                r.leg_id,
                r.tail_no,
                r.flight_no,
                r.origin,
                r.dest,
                r.sched_dep.to_pydatetime(),
                r.sched_arr.to_pydatetime(),
                r.service_date,
            )
        )
    for crew in sorted(world.crews.values(), key=lambda c: c.crew_id):
        rows.crews.append((crew.crew_id, crew.base, crew.rank, crew.is_reserve))
    for pid in sorted(world.pairings):
        pairing = world.pairings[pid]
        if not pairing.dates:
            continue
        rows.pairings.append((pid, pairing.dates[0], pairing.base))
        for seq, leg in enumerate(pairing.leg_ids, start=1):
            rows.pairing_legs.append((pid, seq, leg, leg in pairing.deadhead))
    seeded = {p[0] for p in rows.pairings}
    for crew_id in sorted(world.rosters):
        for pid in world.rosters[crew_id]:
            if pid in seeded:
                rows.assignments.append((crew_id, pid, version))
    _add_history(rows, world, version)
    return rows


def _add_history(rows: SeedRows, world: CrewWorld, version: int) -> None:
    for crew_id in sorted(world.history):
        base = world.crews[crew_id].base
        for n, duty in enumerate(world.history[crew_id], start=1):
            pid, day = f"H-{crew_id}-{n:02d}", duty.legs[0].dep.date()
            rows.pairings.append((pid, day, base))
            for seq, leg in enumerate(duty.legs, start=1):
                dep, arr = leg.dep.astimezone(UTC), leg.arr.astimezone(UTC)
                rows.legs.append((leg.leg_id, HISTORY, HISTORY, base, base, dep, arr, day))
                rows.pairing_legs.append((pid, seq, leg.leg_id, leg.deadhead))
            rows.assignments.append((crew_id, pid, version))


def write(conn: Any, rows: SeedRows, version: int = 1, reset: bool = False) -> dict[str, Any]:
    """Write the rows in one transaction. `conn` is a psycopg connection (or anything with cursor/commit)."""
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM roster.crew_member")
        existing = cur.fetchone()[0]
        if existing and not reset:
            conn.rollback()
            return {"seeded": False, "reason": f"roster already holds {existing} crew members (use --reset)"}
        for table in TABLES_IN_DELETE_ORDER:
            cur.execute(f"DELETE FROM {table}")  # noqa: S608 - fixed table names
        cur.executemany(
            """INSERT INTO network.airport (iata, icao, name, tz, lat, lon, hub, min_turn_minutes)
                           VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                           ON CONFLICT (iata) DO UPDATE SET tz = EXCLUDED.tz, hub = EXCLUDED.hub""",
            rows.airports,
        )
        cur.executemany(
            """INSERT INTO network.flight_leg (leg_id, tail_no, flight_no, origin, dest, sched_dep,
                                                           sched_arr, service_date)
                           VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                           ON CONFLICT (leg_id) DO UPDATE SET sched_dep = EXCLUDED.sched_dep,
                                                              sched_arr = EXCLUDED.sched_arr""",
            rows.legs,
        )
        cur.executemany(
            "INSERT INTO roster.crew_member (crew_id, base, rank, is_reserve) VALUES (%s, %s, %s, %s)", rows.crews
        )
        cur.executemany(
            "INSERT INTO roster.pairing (pairing_id, service_date, base) VALUES (%s, %s, %s)", rows.pairings
        )
        cur.executemany(
            "INSERT INTO roster.pairing_leg (pairing_id, seq, leg_id, deadhead) VALUES (%s, %s, %s, %s)",
            rows.pairing_legs,
        )
        cur.executemany(
            "INSERT INTO roster.assignment (crew_id, pairing_id, roster_version) VALUES (%s, %s, %s)", rows.assignments
        )
        cur.execute(
            """INSERT INTO roster.roster_state (id, version) VALUES (1, %s)
                       ON CONFLICT (id) DO UPDATE SET version = EXCLUDED.version""",
            (version,),
        )
    conn.commit()
    return {"seeded": True, "roster_version": version, **rows.counts()}


def seed(dsn: str, seed: int = 7, version: int = 1, reset: bool = False, connect: Any = None) -> dict[str, Any]:
    from crewops.data.crews import build_world
    from crewops.data.network_sim import NetworkConfig, build_network

    if connect is None:  # pragma: no cover - the real driver; tests pass a fake
        import psycopg

        connect = psycopg.connect
    rows = seed_rows(build_world(build_network(NetworkConfig(seed=seed, days=3))), version)
    with connect(dsn) as conn:
        return write(conn, rows, version, reset)
