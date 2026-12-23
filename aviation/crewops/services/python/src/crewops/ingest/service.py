"""FastAPI app for the ingest-service: start, watch and stop a replay of a simulated day, and poll the live
METAR and NOTAM sources (each behind a circuit breaker; see crewops.ingest.sources)."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

import pandas as pd
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from crewops.common.bus import Bus, MemoryBus
from crewops.common.telemetry import Metrics
from crewops.common.web import base_app
from crewops.data.network_sim import NetworkConfig, Storm, build_network, observations, simulate_day
from crewops.ingest.replay import Replayer, timeline
from crewops.ingest.sources import SourcePoller


class ReplayRequest(BaseModel):
    seed: int = 7
    day: int = Field(0, ge=0, le=30)
    speed: float = Field(60.0, ge=0)
    start: int = Field(0, ge=0)
    storm_hub: str | None = None


Source = Callable[[ReplayRequest], tuple[pd.DataFrame, pd.DataFrame | None]]


# The risk engine, the solver, the graph-builder's seed and `crewops roster seed` all build the simulated airline
# with three days; the schedule's random draws depend on the number of days, so the replay must use as many for
# its legs (and their ids) to be the ones the crews fly.
SIM_DAYS = 3


def simulated_source(req: ReplayRequest) -> tuple[pd.DataFrame, pd.DataFrame]:
    net = build_network(NetworkConfig(seed=req.seed, days=max(SIM_DAYS, req.day + 1)))
    storms = [Storm(req.storm_hub, 15, 4, 120.0)] if req.storm_hub else []
    sim = simulate_day(net, req.day, storms)
    return sim.actual, observations(sim.weather, seed=req.seed)


class ReplayService:
    def __init__(self, bus: Bus, source: Source = simulated_source, metrics: Metrics | None = None) -> None:
        self.bus = bus
        self.source = source
        self.metrics = metrics or Metrics("ingest-service")
        self.replayer: Replayer | None = None
        self.thread: threading.Thread | None = None

    def start(self, req: ReplayRequest) -> dict[str, Any]:
        if self.thread is not None and self.thread.is_alive():
            raise RuntimeError("a replay is already running")
        legs, obs = self.source(req)
        self.replayer = Replayer(self.bus, timeline(legs, obs), speed=req.speed)
        replayer = self.replayer
        self.thread = threading.Thread(target=replayer.run, kwargs={"start": req.start}, daemon=True)
        self.thread.start()
        self.metrics.count("replay", "started")
        return replayer.status()

    def status(self) -> dict[str, Any]:
        return self.replayer.status() if self.replayer else {"state": "IDLE", "offset": 0, "total": 0}

    def stop(self) -> dict[str, Any]:
        if self.replayer is not None:
            self.replayer.stop()
            if self.thread is not None:
                self.thread.join(timeout=5)
        return self.status()


def create_app(
    bus: Bus | None = None, source: Source = simulated_source, poller: SourcePoller | None = None
) -> FastAPI:
    service = ReplayService(bus or MemoryBus(), source, metrics=poller.metrics if poller is not None else None)
    app = base_app("ingest-service", service.metrics, breakers=lambda: poller.breakers if poller else [])
    app.state.service, app.state.poller = service, poller

    @app.post("/replay")
    def replay(req: ReplayRequest) -> dict[str, Any]:
        try:
            return service.start(req)
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.get("/replay/status")
    def status() -> dict[str, Any]:
        return service.status()

    @app.post("/replay/stop")
    def stop() -> dict[str, Any]:
        return service.stop()

    @app.post("/sources/poll")
    def poll() -> dict[str, Any]:
        if poller is None:
            raise HTTPException(status_code=404, detail="no live sources configured")
        return poller.poll_once()

    @app.get("/sources/status")
    def sources_status() -> dict[str, Any]:
        if poller is None:
            return {"configured": False}
        return {"configured": True, "stations": poller.stations, "last": poller.last}

    return app


def build_poller(bus: Bus, env: dict[str, str] | None = None) -> SourcePoller:
    """Sources from the environment: METAR_URL (default the Aviation Weather Center; empty turns it off),
    NOTAM_URL (empty by default, so off) and AIRPORTS (comma-separated ICAO codes)."""
    import os

    from crewops.ingest.sources import AWC_URL, AwcMetarFetcher, HttpNotamFetcher

    env = dict(os.environ) if env is None else env
    metrics = Metrics("ingest-service")
    metar_url = env.get("METAR_URL", AWC_URL)
    notam_url = env.get("NOTAM_URL", "")
    stations = env.get("AIRPORTS", "KATL,KORD,KDFW,KDEN,KJFK,KLGA,KEWR").split(",")
    return SourcePoller(
        bus,
        stations,
        weather=AwcMetarFetcher(metar_url, metrics=metrics) if metar_url else None,
        notams=HttpNotamFetcher(notam_url, metrics=metrics) if notam_url else None,
        metrics=metrics,
    )


def build_default() -> FastAPI:
    """App factory for `crewops serve ingest`. POLL_EVERY_S > 0 starts the live poller in the background."""
    import os

    from crewops.common.bus import bus_from_env

    bus = bus_from_env()
    poller = build_poller(bus)
    every = float(os.environ.get("POLL_EVERY_S", "0"))
    if every > 0:  # pragma: no cover - a background thread against the live sources
        threading.Thread(target=poller.run, args=(threading.Event(), every), daemon=True, name="poller").start()
    return create_app(bus, poller=poller)
