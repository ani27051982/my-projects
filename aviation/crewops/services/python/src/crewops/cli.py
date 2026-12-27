"""The `crewops` command: the ml, risk and notam tools as sub-commands, and `crewops serve <service>`.

crewops ml train --data synthetic
crewops risk risk-eval --days 5
crewops notam eval
crewops serve forecaster --port 8000
crewops serve graph-builder
crewops topics                 # the Kafka topics of contracts/events (a broker that makes none, such as Amazon MSK)
crewops roster seed            # the simulated roster into roster-service's schema (local runs and the e2e)
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import logging
import os
import warnings
from dataclasses import dataclass
from typing import Any

import typer

# Importing the ML stack can warn (PyTorch deprecations) before logging is set up. Hold those warnings and show
# them once the command is known: as JSON log lines for `serve`, the usual way for every other command.
with warnings.catch_warnings(record=True) as _import_warnings:
    warnings.simplefilter("default")
    from crewops.ml.cli import app as ml_app
    from crewops.notam.cli import app as notam_app
    from crewops.risk.cli import app as risk_app
IMPORT_WARNINGS: list[warnings.WarningMessage] = list(_import_warnings)

app = typer.Typer(help="CrewOps Python services and tools", no_args_is_help=True)
app.add_typer(ml_app, name="ml")
app.add_typer(risk_app, name="risk")
app.add_typer(notam_app, name="notam")
roster_app = typer.Typer(help="The simulated roster in PostgreSQL", no_args_is_help=True)
app.add_typer(roster_app, name="roster")


def _replay_import_warnings(to_log: bool) -> None:
    held, IMPORT_WARNINGS[:] = list(IMPORT_WARNINGS), []
    for w in held:
        if to_log:
            text = warnings.formatwarning(w.message, w.category, w.filename, w.lineno).strip()
            logging.getLogger("py.warnings").warning(text)
        else:
            warnings.showwarning(w.message, w.category, w.filename, w.lineno)


@app.callback()
def main(ctx: typer.Context) -> None:
    """CrewOps Python services and tools."""
    if ctx.invoked_subcommand != "serve":
        _replay_import_warnings(to_log=False)


@dataclass(frozen=True)
class ServiceSpec:
    name: str
    factory: str  # module:function returning a FastAPI app
    port: int
    title: str  # the service name in logs, traces and metrics


SERVICES: dict[str, ServiceSpec] = {
    spec.name: spec
    for spec in (
        ServiceSpec("ingest", "crewops.ingest.service:build_default", 8001, "ingest-service"),
        ServiceSpec("notam", "crewops.notam.app:build_default", 8002, "notam-service"),
        ServiceSpec("graph-builder", "crewops.graph.service:build_default", 8003, "graph-builder"),
        ServiceSpec("forecaster", "crewops.forecaster.service:build_default", 8004, "delay-forecaster"),
        ServiceSpec("risk", "crewops.risk.service:build_default", 8005, "risk-engine"),
        ServiceSpec("solver", "crewops.solver.service:build_default", 8006, "recovery-solver"),
        ServiceSpec("briefing", "crewops.briefing.app:build_default", 8007, "briefing-service"),
    )
}
ALIASES = {
    "ingest-service": "ingest",
    "notam-service": "notam",
    "graph": "graph-builder",
    "delay-forecaster": "forecaster",
    "risk-engine": "risk",
    "recovery-solver": "solver",
    "briefing-service": "briefing",
}
SERVICE_ENV = "CREWOPS_SERVICE"
APP_TARGET = "crewops.cli:service_app"


def resolve(service: str) -> ServiceSpec:
    key = ALIASES.get(service, service)
    if key not in SERVICES:
        names = ", ".join(sorted(SERVICES))
        raise typer.BadParameter(f"unknown service {service!r}; choose one of {names}")
    return SERVICES[key]


def service_app() -> Any:
    """uvicorn factory used by `crewops serve`: configures JSON logs (and OTLP export when
    OTEL_EXPORTER_OTLP_ENDPOINT is set) in this process, then builds the named service's app. Running the
    set-up here, not only in `serve`, keeps it right in every uvicorn worker process."""
    from uvicorn.importer import import_from_string

    from crewops.common.logs import configure_logging, configure_otlp

    spec = resolve(os.environ.get(SERVICE_ENV, ""))
    configure_logging(spec.title)
    configure_otlp(spec.title)
    return import_from_string(spec.factory)()


@app.command()
def serve(
    service: str = typer.Argument(..., help="ingest, notam, graph-builder, forecaster, risk, solver or briefing"),
    host: str = typer.Option("0.0.0.0", envvar="HOST", help="bind address"),
    port: int = typer.Option(0, envvar="PORT", help="port (0 = the service's default)"),
    workers: int = typer.Option(1, envvar="WEB_CONCURRENCY", help="uvicorn worker processes"),
    log_level: str = typer.Option("info", envvar="LOG_LEVEL"),
) -> None:
    """Run one FastAPI service with uvicorn, logging one JSON object per line to stdout."""
    import uvicorn

    from crewops.common.logs import configure_logging

    spec = resolve(service)
    os.environ[SERVICE_ENV] = spec.name
    os.environ["LOG_LEVEL"] = log_level.upper()
    configure_logging(spec.title, log_level)
    _replay_import_warnings(to_log=True)
    uvicorn.run(
        APP_TARGET,
        factory=True,
        host=host,
        port=port or spec.port,
        workers=workers,
        log_level=log_level.lower(),
        log_config=None,
        proxy_headers=True,
        forwarded_allow_ips="*",
    )


@app.command("services")
def list_services() -> None:
    """List the services `crewops serve` can run, with their factories and default ports."""
    for spec in SERVICES.values():
        typer.echo(f"{spec.name:14s} {spec.port:5d}  {spec.title:18s} {spec.factory}")


@app.command("topics")
def kafka_topics(
    bootstrap: str = typer.Option("", envvar="KAFKA_BOOTSTRAP", help="brokers (default from Settings)"),
    partitions: int = typer.Option(3),
    replicas: int = typer.Option(-1, help="copies of each partition (-1 = the broker's default)"),
) -> None:
    """Create the Kafka topics and their .dlq twins; topics that exist are left alone."""
    import json

    from crewops.common.config import Settings
    from crewops.common.topics import create_topics

    typer.echo(json.dumps(create_topics(bootstrap or Settings().kafka_bootstrap, partitions, replicas)))


@roster_app.command("seed")
def roster_seed(
    dsn: str = typer.Option("", envvar="POSTGRES_DSN", help="PostgreSQL DSN (default from Settings)"),
    seed: int = typer.Option(7, envvar="SIM_SEED", help="simulated airline seed"),
    version: int = typer.Option(1, help="roster version to start at"),
    reset: bool = typer.Option(False, help="replace a roster that is already there"),
) -> None:
    """Write the simulated crews, pairings and assignments (and their legs) for roster-service."""
    import json

    from crewops.common.config import Settings
    from crewops.data.roster_seed import seed as write_seed

    typer.echo(json.dumps(write_seed(dsn or Settings().postgres_dsn, seed, version, reset)))
