"""The `crewops` command: the ml, risk and notam tools as sub-commands, and `crewops serve <service>`.

    crewops ml train --data synthetic
    crewops risk risk-eval --days 5
    crewops notam eval
    crewops serve forecaster --port 8000
"""
# Author: Animesh Kumar Dubey
from __future__ import annotations

from dataclasses import dataclass

import typer

from crewops.ml.cli import app as ml_app
from crewops.notam.cli import app as notam_app
from crewops.risk.cli import app as risk_app

app = typer.Typer(help="CrewOps Python services and tools", no_args_is_help=True)
app.add_typer(ml_app, name="ml")
app.add_typer(risk_app, name="risk")
app.add_typer(notam_app, name="notam")


@dataclass(frozen=True)
class ServiceSpec:
    name: str
    factory: str  # module:function returning a FastAPI app
    port: int


SERVICES: dict[str, ServiceSpec] = {spec.name: spec for spec in (
    ServiceSpec("ingest", "crewops.ingest.service:build_default", 8001),
    ServiceSpec("notam", "crewops.notam.app:build_default", 8002),
    ServiceSpec("forecaster", "crewops.forecaster.service:build_default", 8004),
    ServiceSpec("risk", "crewops.risk.service:build_default", 8005),
    ServiceSpec("solver", "crewops.solver.service:build_default", 8006),
    ServiceSpec("briefing", "crewops.briefing.app:build_default", 8007),
)}
ALIASES = {"ingest-service": "ingest", "notam-service": "notam", "delay-forecaster": "forecaster",
           "risk-engine": "risk", "recovery-solver": "solver", "briefing-service": "briefing"}


def resolve(service: str) -> ServiceSpec:
    key = ALIASES.get(service, service)
    if key not in SERVICES:
        names = ", ".join(sorted(SERVICES))
        raise typer.BadParameter(f"unknown service {service!r}; choose one of {names}")
    return SERVICES[key]


@app.command()
def serve(service: str = typer.Argument(..., help="ingest, notam, forecaster, risk, solver or briefing"),
          host: str = typer.Option("0.0.0.0", envvar="HOST", help="bind address"),
          port: int = typer.Option(0, envvar="PORT", help="port (0 = the service's default)"),
          workers: int = typer.Option(1, envvar="WEB_CONCURRENCY", help="uvicorn worker processes"),
          log_level: str = typer.Option("info", envvar="LOG_LEVEL")) -> None:
    """Run one FastAPI service with uvicorn."""
    import uvicorn

    spec = resolve(service)
    uvicorn.run(spec.factory, factory=True, host=host, port=port or spec.port, workers=workers,
                log_level=log_level.lower(), proxy_headers=True, forwarded_allow_ips="*")


@app.command("services")
def list_services() -> None:
    """List the services `crewops serve` can run, with their factories and default ports."""
    for spec in SERVICES.values():
        typer.echo(f"{spec.name:12s} {spec.port:5d}  {spec.factory}")
