"""delay-forecaster: POST /forecast takes legs (with whatever actual times are known) and returns a
delay.forecast.v1 payload. The model bundle comes from MODEL_URI; SHADOW_MODEL_URI scores a candidate beside it.
If the model cannot load, the service reports not-ready and the propagation baseline answers, marked as such.

Loading is guarded: a timeout (MODEL_LOAD_TIMEOUT_S) around the download, a retry for connection errors and
timeouts, and a circuit breaker for the model registry. While the model is missing, a forecast request tries
to load it again, at most once per breaker cool-down, so the service becomes ready by itself once MLflow is
back, and never hammers MLflow while it is down."""
# Author: Animesh Kumar Dubey
from __future__ import annotations

import logging
import threading
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import numpy as np
import pandas as pd
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from crewops.common import contracts
from crewops.common.bus import Bus
from crewops.common.config import Settings
from crewops.common.resilience import BreakerState, CircuitBreaker, CircuitOpenError, Retry, Timeout
from crewops.common.telemetry import Metrics
from crewops.common.web import base_app
from crewops.forecaster.baselines import PropagationBaseline
from crewops.forecaster.bundle import ModelBundle, load_bundle
from crewops.graph.features import HORIZONS, FeatureEncoder
from crewops.graph.state import mask_after, weather_until

log = logging.getLogger(__name__)
TOPIC = "delay.forecast.v1"


class LegIn(BaseModel):
    leg_id: str
    tail_no: str | None = None
    flight_no: str | None = None
    carrier: str | None = None
    origin: str
    dest: str
    sched_dep: datetime
    sched_arr: datetime
    act_dep: datetime | None = None
    act_arr: datetime | None = None


class WeatherIn(BaseModel):
    station: str
    observed_at: datetime
    temp_c: float | None = None
    wind_kt: float | None = None
    gust_kt: float | None = None
    visibility_mi: float | None = None
    precip_in: float | None = None


class ForecastRequest(BaseModel):
    as_of: datetime
    legs: list[LegIn] = Field(min_length=1)
    weather: list[WeatherIn] = Field(default_factory=list)
    targets: list[str] | None = None
    horizons: list[int] = Field(default_factory=lambda: list(HORIZONS))
    run_id: str | None = None


def transient_load_error(exc: BaseException) -> bool:
    """Connection problems and timeouts are worth a second try; a missing or broken bundle is not."""
    name = type(exc).__name__
    return isinstance(exc, ConnectionError | TimeoutError) or "Connection" in name or "Timeout" in name


class Forecaster:
    """Loads the champion (and an optional shadow) bundle and turns requests into forecast payloads."""

    def __init__(self, model_uri: str = "", shadow_uri: str = "", metrics: Metrics | None = None,
                 loader: Callable[[str], ModelBundle] = load_bundle, load_timeout_s: float = 120.0,
                 breaker: CircuitBreaker | None = None, retry: Retry | None = None) -> None:
        self.metrics = metrics or Metrics("delay-forecaster")
        self.model_uri, self.shadow_uri = model_uri, shadow_uri
        self.loader = loader
        self.registry_breaker = breaker or CircuitBreaker("model-registry", failure_threshold=2, reset_timeout=60.0,
                                                          metrics=self.metrics)
        self.load_retry = retry or Retry(max_attempts=2, base_delay=1.0, max_delay=5.0,
                                         retry_on=(), retry_if=transient_load_error, name="model-load",
                                         metrics=self.metrics)
        self.load_timeout = Timeout(load_timeout_s, "model-load", max_workers=2)
        self._reload_lock = threading.Lock()
        self.bundle: ModelBundle | None = None
        self.fallback = PropagationBaseline()
        self.fallback_conformal = None
        self._adopt(self._try_load(model_uri))
        shadow = self._try_load(shadow_uri)
        self.shadow: ModelBundle | None = shadow if shadow is not None and shadow.gnn is not None else None

    @property
    def breakers(self) -> list[CircuitBreaker]:
        return [self.registry_breaker]

    def _adopt(self, loaded: ModelBundle | None) -> None:
        """Take a freshly loaded bundle; remember a failed load so a later request can try again."""
        self.load_failed = loaded is None and bool(self.model_uri)
        if loaded is None:
            return
        self.bundle = loaded if loaded.gnn is not None else None
        # Without a graph model, the bundle's own fitted (and calibrated) propagation baseline still answers.
        self.fallback = loaded.propagation
        self.fallback_conformal = loaded.conformal.get("propagation")

    def _try_load(self, uri: str) -> ModelBundle | None:
        if not uri:
            return None
        try:
            bundle = self.load_retry.call(self.registry_breaker.call, self.load_timeout.call, self.loader, uri)
        except CircuitOpenError as exc:
            log.warning("not loading %s: %s", uri, exc)
            self.metrics.count("model.load", "circuit_open")
            return None
        except Exception as exc:  # noqa: BLE001 - any load failure means not-ready plus the baseline
            log.warning("cannot load model from %s: %s", uri, exc)
            self.metrics.count("model.load", "error")
            return None
        if bundle.gnn is None:
            log.warning("bundle at %s has no graph model; the propagation baseline answers", uri)
            self.metrics.count("model.load", "no_graph_model")
        return bundle

    def maybe_reload(self) -> bool:
        """After a failed load, try again when the registry breaker allows it; True if the model is now in."""
        if not self.load_failed or self.registry_breaker.state is BreakerState.OPEN:
            return False
        if not self._reload_lock.acquire(blocking=False):
            return False  # another request is already loading
        try:
            self._adopt(self._try_load(self.model_uri))
        finally:
            self._reload_lock.release()
        if self.bundle is not None:
            self.metrics.count("model.load", "reloaded")
        return self.bundle is not None

    def ready(self) -> bool:
        return self.bundle is not None

    def describe(self) -> dict[str, Any]:
        return {"ready": self.ready(), "model_version": self.bundle.version if self.bundle else "propagation-baseline",
                "baseline": self.bundle is None, "shadow_version": self.shadow.version if self.shadow else None}

    def _inputs(self, req: ForecastRequest) -> tuple[pd.DataFrame, pd.DataFrame, list[str]]:
        bad = sorted(set(req.horizons) - set(HORIZONS))
        if bad:
            raise ValueError(f"unsupported horizons {bad}; use {list(HORIZONS)}")
        legs = mask_after(pd.DataFrame([leg.model_dump() for leg in req.legs]), req.as_of)
        weather = weather_until(pd.DataFrame([w.model_dump() for w in req.weather]) if req.weather else None,
                                req.as_of)
        cut = pd.Timestamp(req.as_of)
        cut = cut.tz_localize("UTC") if cut.tzinfo is None else cut.tz_convert("UTC")
        targets = req.targets if req.targets is not None else legs.loc[legs["sched_dep"] > cut, "leg_id"].tolist()
        return legs, weather, targets

    def _score(self, bundle: ModelBundle | None, req: ForecastRequest, legs: pd.DataFrame,
               weather: pd.DataFrame, targets: list[str]) -> dict[str, Any]:
        encoder = bundle.encoder if bundle is not None else FeatureEncoder()
        frame = encoder.leg_features(legs, weather, tuple(req.horizons), targets)
        if bundle is not None and len(frame):
            start = float(frame["t_min"].min()) - 60 * (bundle.seq_len + 1)
            table = encoder.airport_hours(legs, weather, start, float(frame["t_min"].max()))
            pred = bundle.predict("gnn", frame, table)
            version, baseline = bundle.version, False
        else:
            pred = self.fallback.predict(frame) if len(frame) else np.zeros((0, 3))
            if self.fallback_conformal is not None and len(frame):
                pred = self.fallback_conformal.apply(pred, frame["horizon_min"].to_numpy())
            version, baseline = "propagation-baseline", True
        forecasts = [{"leg_id": str(leg), "horizon_min": int(h), "p10": round(float(p[0]), 2),
                      "p50": round(float(p[1]), 2), "p90": round(float(p[2]), 2)}
                     for leg, h, p in zip(frame["leg_id"], frame["horizon_min"], pred, strict=True)]
        payload = {"event_id": str(uuid.uuid4()), "occurred_at": datetime.now(UTC).isoformat(),
                   "run_id": req.run_id or f"run-{uuid.uuid4().hex[:12]}", "model_version": version,
                   "baseline": baseline, "forecasts": forecasts}
        contracts.validate(TOPIC, payload)
        return payload

    def forecast(self, req: ForecastRequest) -> dict[str, Any]:
        started = time.perf_counter()
        self.maybe_reload()
        legs, weather, targets = self._inputs(req)
        primary = self._score(self.bundle, req, legs, weather, targets)
        shadow = None
        if self.shadow is not None:
            shadow = self._score(self.shadow, req, legs, weather, targets)
            shadow["run_id"] = primary["run_id"]
            self.metrics.count(TOPIC, "shadow")
        self.metrics.observe("forecast", time.perf_counter() - started)
        self.metrics.count(TOPIC, "baseline" if primary["baseline"] else "ok")
        return {"forecast": primary, "shadow": shadow}


def create_app(settings: Settings | None = None, bus: Bus | None = None,
               forecaster: Forecaster | None = None) -> FastAPI:
    settings = settings or Settings()
    service = forecaster or Forecaster(settings.model_uri, settings.shadow_model_uri,
                                       load_timeout_s=settings.model_load_timeout_s)
    app = base_app("delay-forecaster", service.metrics, ready=service.ready, breakers=lambda: service.breakers)
    app.state.forecaster = service

    @app.get("/model")
    def model() -> dict[str, Any]:
        return service.describe()

    @app.post("/forecast")
    def forecast(req: ForecastRequest) -> dict[str, Any]:
        try:
            result = service.forecast(req)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if bus is not None:
            bus.publish(TOPIC, result["forecast"]["run_id"], result["forecast"])
        return result

    return app


def build_default() -> FastAPI:
    """App factory for `crewops serve forecaster`: settings and the bus from the environment."""
    from crewops.common.bus import bus_from_env

    return create_app(Settings(), bus_from_env())
