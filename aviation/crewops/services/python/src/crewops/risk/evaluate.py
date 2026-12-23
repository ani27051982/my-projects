"""Evaluation of breach risk on simulated days: Monte Carlo against the deterministic propagation baseline.

For every simulated day, both methods start from the same stand-in forecast. The Monte Carlo
engine gives each crew a probability; the baseline pushes p50 delays through the rotations and
says 0 or 1. The truth is what the simulator's actual delays did to each crew's duty, scored with
the same rules. Both are compared with the Brier score (lower is better).
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from crewops.common.paths import project_root
from crewops.data.crews import CrewConfig, build_world
from crewops.data.network_sim import NetworkConfig, build_network, forecast_payload, simulate_day
from crewops.risk.engine import RiskEngine


def brier(p: np.ndarray, y: np.ndarray) -> float:
    return float(np.mean((np.asarray(p, dtype=float) - np.asarray(y, dtype=float)) ** 2)) if len(y) else 0.0


def reliability(p: np.ndarray, y: np.ndarray, bins: int = 10) -> list[dict[str, float]]:
    edges = np.linspace(0, 1, bins + 1)
    out = []
    for lo, hi in zip(edges[:-1], edges[1:], strict=True):
        m = (p >= lo) & ((p < hi) if hi < 1 else (p <= hi))
        if m.any():
            out.append(
                {
                    "from": round(float(lo), 2),
                    "to": round(float(hi), 2),
                    "n": int(m.sum()),
                    "mean_predicted": round(float(p[m].mean()), 4),
                    "observed": round(float(y[m].mean()), 4),
                }
            )
    return out


def _block(p_mc: np.ndarray, p_ind: np.ndarray, p_det: np.ndarray, y: np.ndarray) -> dict[str, Any]:
    base_rate = float(y.mean()) if len(y) else 0.0
    b_mc, b_ind, b_det = brier(p_mc, y), brier(p_ind, y), brier(p_det, y)
    b_clim = brier(np.full(len(y), base_rate), y)
    winner = "monte_carlo" if b_mc < b_det else ("propagation_baseline" if b_det < b_mc else "tie")
    return {
        "positives": int(y.sum()),
        "base_rate": round(base_rate, 4),
        "brier_monte_carlo": round(b_mc, 5),
        "brier_monte_carlo_no_airport_hour_correlation": round(b_ind, 5),
        "brier_propagation_baseline": round(b_det, 5),
        "brier_climatology_in_sample": round(b_clim, 5),
        "brier_skill_vs_baseline": round(1 - b_mc / b_det, 4) if b_det > 0 else None,
        "winner": winner,
    }


def evaluate(days: int = 20, seed: int = 7, paths: int = 2000, rho: float = 0.5) -> dict[str, Any]:
    net = build_network(NetworkConfig(seed=seed, days=days + 2))
    world = build_world(net, config=CrewConfig(seed=seed + 4))
    engine = RiskEngine(world, paths=paths, rho=rho)
    cols: dict[str, list[np.ndarray]] = {
        k: [] for k in ("mc_b", "ind_b", "det_b", "y_b", "mc_m", "ind_m", "det_m", "y_m")
    }
    per_day = []
    for i in range(1, days + 1):
        sim = simulate_day(net, i)
        day = sim.service_date
        run_id = f"eval-{seed}-{i}"
        fc = forecast_payload(sim.forecasts, run_id)
        run_time = float(sim.planned["sched_dep"].min().timestamp()) - 3600.0
        mc = engine.score(day, engine.sample(day, fc, run_id, run_time))
        ind = engine.score(day, engine.sample(day, fc, run_id + "-ind", run_time, rho=0.0))
        det = engine.score(day, engine.deterministic(day, fc, run_time))
        truth = engine.score(day, engine.from_actual(day, sim.actual))
        for key, risks in (("mc", mc), ("ind", ind), ("det", det), ("y", truth)):
            cols[f"{key}_b"].append(np.array([r.p_breach for r in risks]))
            cols[f"{key}_m"].append(np.array([r.p_missed for r in risks]))
        y = cols["y_b"][-1]
        storm_hours = int((sim.weather["intensity"] > 20).sum())
        per_day.append(
            {
                "day": day.isoformat(),
                "crew_duties": len(y),
                "breaches": int(y.sum()),
                "storm_airport_hours": storm_hours,
                "brier_monte_carlo": round(brier(cols["mc_b"][-1], y), 5),
                "brier_propagation_baseline": round(brier(cols["det_b"][-1], y), 5),
            }
        )
    cat = {k: np.concatenate(v) if v else np.zeros(0) for k, v in cols.items()}
    breach = _block(cat["mc_b"], cat["ind_b"], cat["det_b"], cat["y_b"])
    missed = _block(cat["mc_m"], cat["ind_m"], cat["det_m"], cat["y_m"])
    mc_days = sum(1 for d in per_day if d["brier_monte_carlo"] < d["brier_propagation_baseline"])
    return {
        "what": "Brier score of per-crew duty-breach and missed-connection predictions on simulated days",
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "seed": seed,
        "days": days,
        "paths": paths,
        "rho": rho,
        "crew_duties": int(len(cat["y_b"])),
        "duty_breach": breach,
        "missed_connection": missed,
        "days_monte_carlo_better_on_breach": mc_days,
        "reliability_duty_breach_monte_carlo": reliability(cat["mc_b"], cat["y_b"]),
        "per_day": per_day,
        "notes": [
            "Synthetic data only: the airline, crews, weather and delays come from crewops.data.network_sim.",
            "The forecasts are a stand-in for the delay GNN, drawn from the simulator's own shock "
            "distributions with a horizon-dependent error on storm intensity, so this measures the "
            "Monte Carlo layer, not a learned model. With a real model the gap could be larger or smaller.",
            "The stand-in forecasts own departure delay only; arrival holding at stormy destinations is in "
            "the simulator but not in the forecast, so both methods under-predict late arrivals.",
            "Truth is scored with the same rule arithmetic as the predictions (FDP and flight time from the "
            "scheduled report, rest before the next scheduled duty, cumulative windows).",
            "The climatology Brier uses the base rate of the same days, so it is an optimistic reference.",
            "The airport-hour correlation barely changes per-crew marginal probabilities (compare the "
            "no-correlation row); it matters for joint outcomes such as plan robustness and cluster size.",
        ],
    }


def write(result: dict[str, Any], path: Path | None = None) -> Path:
    path = path or project_root() / "ml" / "results" / "risk-eval.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=2) + "\n")
    return path
