# Author: Animesh Kumar Dubey
"""Training data from real traffic, as Parquet files.

    python -m app.dataset --out /data --days 30

writes two sets:

- decisions/date=YYYY-MM-DD/part.parquet from the payout database: what was known at each decision,
  the probability of every route, and what happened. No names, accounts or merchant ids.
- spreads/date=YYYY-MM-DD/part.parquet from ClickHouse: observed FX spreads.

Each day is replaced as a whole, so running the export again is safe. app/train.py reads both.
"""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np
import psycopg
import pyarrow as pa
import pyarrow.dataset as ds
import pyarrow.parquet as pq

from app.clickhouse import ClickHouse
from app.features import Context, Route, encode_candidates
from app.fx import DEFAULT_SPREAD_BPS
from app.rewards import reward

DECISIONS = """
    SELECT d.id::text AS decision_id, p.corridor, p.amount::float8 AS amount,
           coalesce(p.purpose, 'OTHER') AS purpose, p.merchant_tier, d.attempt_no,
           d.policy_version, d.mode, d.chosen_route, d.propensities, d.inputs,
           a.status = 'SETTLED' AS success, a.fee_amount::float8 AS fee, a.latency_ms, a.iso_reason,
           extract(epoch FROM a.updated_at - a.created_at)::float8 AS seconds_to_answer,
           d.created_at
    FROM payouts.route_decision d
    JOIN payouts.payout p ON p.id = d.payout_id
    JOIN payouts.attempt a ON a.decision_id = d.id
    WHERE a.status IN ('SETTLED', 'SOFT_FAILED', 'HARD_FAILED')
      AND d.created_at >= %(start)s AND d.created_at < %(end)s
    ORDER BY d.created_at, d.id
"""
ROUTES = """
    SELECT route_id, partner, rail, fee_bps::float8, fixed_fee::float8, nominal_hours::float8
    FROM payouts.route
"""
SPREADS = """
    SELECT corridor, routeId AS route_id, partner, rail, amount, hour, weekday,
           spreadBps AS spread_bps, occurredAt AS occurred_at
    FROM fx_observations FINAL
    WHERE toDate(occurredAt) = {day:Date} ORDER BY occurredAt, eventId
"""
SCHEMA = pa.schema(
    [
        ("decision_id", pa.string()),
        ("corridor", pa.string()),
        ("amount", pa.float64()),
        ("purpose", pa.string()),
        ("merchant_tier", pa.string()),
        ("attempt_no", pa.int32()),
        ("policy_version", pa.string()),
        ("mode", pa.string()),
        ("chosen_route", pa.string()),
        ("propensities", pa.string()),
        ("inputs", pa.string()),
        ("success", pa.bool_()),
        ("fee", pa.float64()),
        ("latency_ms", pa.int64()),
        ("iso_reason", pa.string()),
        ("seconds_to_answer", pa.float64()),
        ("created_at", pa.timestamp("us", tz="UTC")),
        ("routes", pa.string()),
    ]
)
LEARNED_MODES = ("bandit", "canary")  # rules give one route probability 1, which teaches nothing


def _replace(path: Path, table: pa.Table) -> None:
    """Write next to the old file and swap, so a reader never sees half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    pq.write_table(table, temporary, compression="zstd")
    temporary.replace(path)


def export_decisions(conn: psycopg.Connection, day: date, out: Path) -> int:
    start = datetime(day.year, day.month, day.day, tzinfo=UTC)
    routes = {r[0]: list(r) for r in conn.execute(ROUTES).fetchall()}
    with conn.cursor(row_factory=psycopg.rows.dict_row) as cursor:
        cursor.execute(DECISIONS, {"start": start, "end": start + timedelta(days=1)})
        rows = cursor.fetchall()
    for row in rows:
        # The price list as it is now travels with the row, so later price changes cannot alter it.
        row["routes"] = json.dumps([routes[r] for r in json.loads(row["propensities"])])
    if rows:
        path = out / "decisions" / f"date={day}" / "part.parquet"
        _replace(path, pa.Table.from_pylist(rows, SCHEMA))
    return len(rows)


def export_spreads(store: ClickHouse, day: date, out: Path) -> int:
    table = pq.read_table(pa.BufferReader(store.parquet(SPREADS, day=day.isoformat())))
    if table.num_rows:
        _replace(out / "spreads" / f"date={day}" / "part.parquet", table)
    return table.num_rows


def _read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return ds.dataset(path, format="parquet", partitioning="hive").to_table().to_pylist()


def load_decisions(root: Path) -> dict:
    """The log that app/train.py trains on, in time order."""
    feats, actions, probs, success, cost, hours, contexts, candidates = ([] for _ in range(8))
    rows = [r for r in _read(root / "decisions") if r["mode"] in LEARNED_MODES]
    for row in sorted(rows, key=lambda r: (r["created_at"], r["decision_id"])):
        inputs = json.loads(row["inputs"])
        routes = [Route(*values) for values in json.loads(row["routes"])]
        propensities = json.loads(row["propensities"])
        ctx = Context(
            row["corridor"],
            row["amount"],
            inputs["hour"],
            inputs["weekday"],
            row["purpose"],
            row["merchant_tier"],
        )
        chosen = [r.route_id for r in routes].index(row["chosen_route"])
        spread = inputs["spread_bps"].get(row["chosen_route"], DEFAULT_SPREAD_BPS)
        feats.append(encode_candidates(ctx, routes, inputs["health"], inputs["spread_bps"]))
        actions.append(chosen)
        probs.append(np.array([propensities[r.route_id] for r in routes]))
        success.append(float(row["success"]))
        # Charged fee plus the spread that was measured for this partner at that moment.
        cost.append((row["fee"] / row["amount"] * 1e4 + spread) if row["success"] else 0.0)
        hours.append(routes[chosen].nominal_hours if row["success"] else 0.0)
        contexts.append(ctx)
        candidates.append(routes)
    return {
        "sim": None,
        "feats": feats,
        "actions": np.array(actions, dtype=int),
        "probs": probs,
        "rewards": np.array([reward(*x) for x in zip(success, cost, hours, strict=True)]),
        "success": np.array(success),
        "cost": np.array(cost),
        "hours": np.array(hours),
        "contexts": contexts,
        "candidates": candidates,
    }


def load_spreads(root: Path) -> tuple[list[tuple[Context, Route]], np.ndarray]:
    rows = sorted(_read(root / "spreads"), key=lambda r: r["occurred_at"])
    pairs = [
        (
            Context(r["corridor"], r["amount"], r["hour"], r["weekday"]),
            Route(r["route_id"], r["partner"], r["rail"], 0.0, 0.0, 0.0),
        )
        for r in rows
    ]
    return pairs, np.array([r["spread_bps"] for r in rows])


def days_before(today: date, count: int) -> Iterable[date]:
    return (today - timedelta(days=n) for n in range(count, -1, -1))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--days", type=int, default=1, help="days before today to export again")
    args = parser.parse_args(argv)
    store = ClickHouse.from_env()
    total = {"decisions": 0, "spreads": 0}
    with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=10) as conn:
        conn.read_only = True
        for day in days_before(datetime.now(UTC).date(), args.days):
            total["decisions"] += export_decisions(conn, day, args.out)
            total["spreads"] += export_spreads(store, day, args.out)
    print(json.dumps(total))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
