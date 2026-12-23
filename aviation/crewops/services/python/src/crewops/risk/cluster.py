"""Groups at-risk crews into clusters the solver can work on together.

Crews at the same base whose most delayed leg leaves the same airport in the same block of hours
form one cluster, and crews at the same base that share a leg (a captain and first officer on one
pairing, or two crews on one aircraft) always end up in the same cluster.
"""
# Author: Animesh Kumar Dubey
from __future__ import annotations

from datetime import UTC, date, datetime
from typing import TYPE_CHECKING

from crewops.data import airports
from crewops.risk.scorer import LegTable

if TYPE_CHECKING:  # pragma: no cover
    from crewops.risk.engine import CrewRisk


class _UnionFind:
    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def find(self, x: str) -> str:
        self.parent.setdefault(x, x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def cluster_key(risk: CrewRisk, table: LegTable, window_h: int, day: date) -> str:
    i = table.index[risk.critical_leg]
    origin = str(table.origin[i])
    local = datetime.fromtimestamp(table.sched_dep[i], UTC).astimezone(airports.tz(origin))
    bucket = (local.hour // window_h) * window_h
    return f"CL-{day:%Y%m%d}-{risk.base}-{origin}-{bucket:02d}"


def assign_clusters(risks: list[CrewRisk], threshold: float, table: LegTable, window_h: int,
                    day: date) -> dict[str, str]:
    """Map every at-risk crew to a cluster id (crews below the threshold are left out)."""
    hot = [r for r in risks if max(r.p_breach, r.p_missed) >= threshold]
    uf = _UnionFind()
    keys = {r.crew_id: cluster_key(r, table, window_h, day) for r in hot}
    for r in hot:
        uf.union("crew:" + r.crew_id, "key:" + keys[r.crew_id])
        for leg in r.leg_ids:
            uf.union("crew:" + r.crew_id, f"leg:{r.base}:{leg}")
    members: dict[str, list[str]] = {}
    for r in hot:
        members.setdefault(uf.find("crew:" + r.crew_id), []).append(r.crew_id)
    out = {}
    for crews in members.values():
        name = min(keys[c] for c in crews)
        for c in crews:
            out[c] = name
    return out
