"""Solve-time measurement on a simulated hub thunderstorm.

A storm is forced at a hub in the afternoon, the risk engine scores the day, and the solver is
asked for plans twice: for the largest risk cluster, and for every at-risk crew based at the storm
hub. Problem sizes, seconds and status go to ml/results/solver-timing.json.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import json
import platform
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from crewops.common.bus import MemoryBus, envelope
from crewops.common.paths import project_root
from crewops.data.crews import build_world
from crewops.data.network_sim import NetworkConfig, Storm, build_network, forecast_payload, simulate_day
from crewops.risk.engine import RiskEngine
from crewops.solver.worker import InMemoryProvider, SolveWorker


def measure(
    seed: int = 7,
    hub: str = "ATL",
    start_local_hour: int = 15,
    hours: int = 4,
    peak: float = 120.0,
    paths: int = 2000,
    deadline_s: int = 60,
    workers: int = 8,
    repeats: int = 3,
) -> dict[str, Any]:
    net = build_network(NetworkConfig(seed=seed, days=3))
    world = build_world(net)
    storm = Storm(hub, start_local_hour, hours, peak)
    sim = simulate_day(net, 1, storms=[storm])
    engine = RiskEngine(world, paths=paths)
    run_id = f"timing-{seed}"
    forecast = forecast_payload(sim.forecasts, run_id)
    run = engine.run(forecast, run_id=run_id)
    at_hub = sorted({c for cid, crews in run.clusters.items() for c in crews if world.crews[c].base == hub})
    biggest = max(run.clusters, key=lambda k: (len(run.clusters[k]), k)) if run.clusters else None
    problems = []
    cases = [
        ("largest_cluster", biggest, run.clusters.get(biggest, []) if biggest else []),
        (f"all_at_risk_crews_at_{hub}", f"CL-{sim.service_date:%Y%m%d}-{hub}-ALL", at_hub),
    ]
    for name, cluster_id, crew_ids in cases:
        if not crew_ids:
            continue
        runs = []
        for k in range(repeats):
            worker = SolveWorker(
                InMemoryProvider(engine, forecast, sim.service_date, run_id), MemoryBus(), workers=workers
            )
            request = envelope(
                {
                    "scenario_id": f"sc-{name}-{k}",
                    "cluster_id": str(cluster_id),
                    "crew_ids": list(crew_ids),
                    "deadline_s": deadline_s,
                    "roster_version": 1,
                }
            )
            t0 = time.perf_counter()
            out = worker.handle(request)
            wall = time.perf_counter() - t0
            assert out is not None and worker.last is not None
            runs.append((wall, worker.last, out))
        wall, stats, out = max(runs, key=lambda r: r[0])
        problems.append(
            {
                "case": name,
                "cluster_id": cluster_id,
                "crews_at_risk": len(crew_ids),
                "crews_in_scope": stats.crews_in_scope,
                "pairings_in_scope": stats.pairings_in_scope,
                "legal_choices": stats.choices,
                "rule_checks": stats.rule_checks,
                "model": stats.model,
                "status": out["status"],
                "proven_optimal": out["proven_optimal"],
                "plans": len(out["options"]),
                "compile_seconds": round(stats.compile_seconds, 3),
                "solve_seconds": round(stats.solve_seconds, 3),
                "total_seconds_worst_of_runs": round(wall, 3),
                "total_seconds_all_runs": [round(r[0], 3) for r in runs],
                "best_plan": {k: out["options"][0][k] for k in ("cost", "robustness", "crews_changed")}
                if out["options"]
                else None,
            }
        )
    return {
        "what": "Recovery solve time on a simulated hub thunderstorm (compile legal choices + CP-SAT + 3 plans)",
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "storm": {"hub": hub, "start_local_hour": start_local_hour, "hours": hours, "peak_minutes": peak},
        "day": sim.service_date.isoformat(),
        "seed": seed,
        "paths": paths,
        "deadline_s": deadline_s,
        "cp_sat_workers": workers,
        "machine": {"python": platform.python_version(), "cpus": _cpus()},
        "risk_run_seconds": round(run.elapsed_s, 3),
        "risk_items": len(run.items),
        "clusters": {k: len(v) for k, v in sorted(run.clusters.items())},
        "problems": problems,
        "notes": [
            "Synthetic airline and crews from crewops.data; the design target is p95 under 60 seconds.",
            "Seconds are wall-clock on the machine named above, worst of the repeated runs.",
        ],
    }


def _cpus() -> int:
    import os

    return os.cpu_count() or 1


def write(result: dict[str, Any], path: Path | None = None) -> Path:
    path = path or project_root() / "ml" / "results" / "solver-timing.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=2) + "\n")
    return path
