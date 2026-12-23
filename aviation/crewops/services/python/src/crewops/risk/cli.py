"""Command line for the simulated airline, the risk evaluation and the solver timing."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import json
from pathlib import Path

import typer

from crewops.data.crews import build_world, summary
from crewops.data.network_sim import NetworkConfig, Storm, build_network, forecast_payload, simulate_day
from crewops.risk import evaluate
from crewops.risk.engine import RiskEngine

app = typer.Typer(help="CrewOps simulation, risk evaluation and solver timing.", no_args_is_help=True)


@app.command("simulate-day")
def simulate_day_cmd(
    seed: int = typer.Option(7, help="Random seed"),
    day: int = typer.Option(1, help="Day index inside a 3-day horizon (0-2)"),
    storm_hub: str = typer.Option("", help="Force an afternoon thunderstorm at this hub"),
    peak: float = typer.Option(120.0, help="Storm peak shock in minutes"),
    paths: int = typer.Option(2000, help="Monte Carlo paths"),
    out: Path | None = typer.Option(None, help="Write the day's legs as CSV here"),
) -> None:
    """Simulate one day of the synthetic airline and score its crews."""
    net = build_network(NetworkConfig(seed=seed, days=max(3, day + 2)))
    world = build_world(net)
    storms = [Storm(storm_hub, 15, 4, peak)] if storm_hub else []
    sim = simulate_day(net, day, storms)
    engine = RiskEngine(world, paths=paths)
    run = engine.run(forecast_payload(sim.forecasts, f"sim-{seed}-{day}"))
    if out is not None:
        sim.actual.to_csv(out, index=False)
    typer.echo(
        json.dumps(
            {
                "day": sim.service_date.isoformat(),
                "legs": len(sim.actual),
                "mean_dep_delay_min": round(float(sim.actual["dep_delay"].mean()), 1),
                "mean_arr_delay_min": round(float(sim.actual["arr_delay"].mean()), 1),
                "world": summary(world),
                "risk_items": len(run.items),
                "clusters": {k: len(v) for k, v in run.clusters.items()},
                "risk_seconds": round(run.elapsed_s, 3),
            },
            indent=2,
        )
    )


@app.command("risk-eval")
def risk_eval_cmd(
    days: int = typer.Option(20, help="Simulated days"),
    seed: int = typer.Option(7),
    paths: int = typer.Option(2000),
    out: Path | None = typer.Option(None),
) -> None:
    """Brier score of Monte Carlo breach risk against the propagation baseline; writes risk-eval.json."""
    result = evaluate.evaluate(days=days, seed=seed, paths=paths)
    path = evaluate.write(result, out)
    typer.echo(
        json.dumps(
            {
                "written": str(path),
                "duty_breach": result["duty_breach"],
                "missed_connection": result["missed_connection"],
            },
            indent=2,
        )
    )


@app.command("solver-timing")
def solver_timing_cmd(
    seed: int = typer.Option(7),
    hub: str = typer.Option("ATL"),
    peak: float = typer.Option(120.0),
    deadline: int = typer.Option(60),
    repeats: int = typer.Option(3),
    paths: int = typer.Option(2000),
    out: Path | None = typer.Option(None),
) -> None:
    """Solve time on a simulated hub thunderstorm; writes solver-timing.json."""
    from crewops.solver import timing

    result = timing.measure(seed=seed, hub=hub, peak=peak, deadline_s=deadline, repeats=repeats, paths=paths)
    path = timing.write(result, out)
    typer.echo(json.dumps({"written": str(path), "problems": result["problems"]}, indent=2))
