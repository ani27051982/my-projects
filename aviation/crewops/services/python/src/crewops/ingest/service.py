"""FastAPI app for the ingest-service: start, watch and stop a replay of a simulated day."""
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


class ReplayRequest(BaseModel):
    seed: int = 7
    day: int = Field(0, ge=0, le=30)
    speed: float = Field(60.0, ge=0)
    start: int = Field(0, ge=0)
    storm_hub: str | None = None


Source = Callable[[ReplayRequest], tuple[pd.DataFrame, pd.DataFrame | None]]


def simulated_source(req: ReplayRequest) -> tuple[pd.DataFrame, pd.DataFrame]:
    net = build_network(NetworkConfig(seed=req.seed, days=req.day + 1))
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


def create_app(bus: Bus | None = None, source: Source = simulated_source) -> FastAPI:
    service = ReplayService(bus or MemoryBus(), source)
    app = base_app("ingest-service", service.metrics)
    app.state.service = service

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

    return app
