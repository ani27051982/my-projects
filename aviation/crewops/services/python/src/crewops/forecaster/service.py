"""delay-forecaster: turns graph snapshots into delay.forecast.v1.

- Kafka (KAFKA_BOOTSTRAP set): consumes network.snapshot.v1 in group `delay-forecaster`, reads the snapshot's
  features (<lake_path>/legs.parquet, and graph.pt for the graph model) and publishes delay.forecast.v1 for its
  legs under the snapshot's run_id. A snapshot that cannot be read goes to network.snapshot.v1.dlq. The event's
  occurred_at is the time the forecast was made for (the snapshot's as_of), which risk-engine and recovery-solver
  read as "now".
- HTTP: POST /forecast takes legs (with whatever actual times are known) and returns a delay.forecast.v1 payload.

The model bundle comes from MODEL_URI; SHADOW_MODEL_URI scores a candidate beside it on POST /forecast (not for
snapshots). Both may name an MLflow alias (models:/delay-gnn@champion): every MODEL_CHECK_S (300) the version behind
it is looked up, and a new one is loaded, so a promotion or a rollback needs no restart. Without a model the
propagation baseline answers, marked as such; the service is not ready only when a configured model failed to
load (or its consumer is down).

Loading is guarded: a timeout (MODEL_LOAD_TIMEOUT_S) around the download, a retry for connection errors and
timeouts, and a circuit breaker for the model registry. While the model is missing, a forecast request tries
to load it again, at most once per breaker cool-down, so the service becomes ready by itself once MLflow is
back, and never hammers MLflow while it is down."""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import io
import logging
import re
import threading
import time
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from crewops.common import contracts, lake
from crewops.common.bus import Bus
from crewops.common.config import Settings
from crewops.common.consumers import (
    ConsumeFn,
    ConsumerRunner,
    consumer_lifespan,
    group_id,
    kafka_consumers,
    runners_ready,
)
from crewops.common.resilience import BreakerState, CircuitBreaker, CircuitOpenError, Retry, Timeout
from crewops.common.telemetry import Metrics
from crewops.common.web import base_app
from crewops.forecaster.baselines import PropagationBaseline
from crewops.forecaster.bundle import ModelBundle, load_bundle
from crewops.graph.features import HORIZONS, FeatureEncoder
from crewops.graph.state import as_utc, mask_after, weather_until

log = logging.getLogger(__name__)
TOPIC = "delay.forecast.v1"
SNAPSHOT_TOPIC = "network.snapshot.v1"


def read_snapshot(lake_path: str) -> tuple[pd.DataFrame, str]:
    """The feature rows of a snapshot and the path of its graph file (a local folder or object storage)."""
    base = lake_path.rstrip("/")
    frame = pd.read_parquet(io.BytesIO(lake.read(f"{base}/legs.parquet")))
    missing = {"leg_id", "horizon_min", "prop_point"} - set(frame.columns)
    if missing:
        raise ValueError(f"snapshot {lake_path} lacks columns {sorted(missing)}")
    return frame, f"{base}/graph.pt"


def predict_from_graph(bundle: ModelBundle, frame: pd.DataFrame, graph_path: str) -> np.ndarray:
    """Score the snapshot's graph with the bundle's graph model. Leg features are re-encoded and the raw airport-hour
    sequences scaled with the bundle's own statistics; edges are taken as built. Rows come back in the frame's
    order, which is the graph's leg order."""
    import torch

    assert bundle.gnn is not None
    graph = torch.load(io.BytesIO(lake.read(graph_path)), weights_only=False)
    graph["leg"].x = torch.tensor(bundle.encoder.matrix(frame.reset_index(drop=True)), dtype=torch.float32)
    graph["airport_hour"].x_seq = torch.tensor(bundle.encoder.airport_matrix(graph["airport_hour"].x_seq.numpy()))
    bundle.gnn.eval()
    with torch.no_grad():
        pred = bundle.gnn(graph).numpy()
    if "gnn" in bundle.conformal:
        pred = bundle.conformal["gnn"].apply(pred, frame["horizon_min"].to_numpy())
    return pred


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


def registry_version(uri: str) -> str | None:
    """The model version an MLflow alias (models:/name@alias) names now; None for any other address."""
    found = re.fullmatch(r"models:/([^/@]+)@([^/@]+)", uri)
    if found is None:
        return None
    from mlflow import MlflowClient

    return str(MlflowClient().get_model_version_by_alias(*found.groups()).version)


def transient_load_error(exc: BaseException) -> bool:
    """Connection problems and timeouts are worth a second try; a missing or broken bundle is not."""
    name = type(exc).__name__
    return isinstance(exc, ConnectionError | TimeoutError) or "Connection" in name or "Timeout" in name


class Forecaster:
    """Loads the champion (and an optional shadow) bundle and turns requests into forecast payloads."""

    def __init__(
        self,
        model_uri: str = "",
        shadow_uri: str = "",
        metrics: Metrics | None = None,
        loader: Callable[[str], ModelBundle] = load_bundle,
        load_timeout_s: float = 120.0,
        breaker: CircuitBreaker | None = None,
        retry: Retry | None = None,
        version_of: Callable[[str], str | None] = registry_version,
        check_every_s: float = 300.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.metrics = metrics or Metrics("delay-forecaster")
        self.model_uri, self.shadow_uri = model_uri, shadow_uri
        self.loader = loader
        self.registry_breaker = breaker or CircuitBreaker(
            "model-registry", failure_threshold=2, reset_timeout=60.0, metrics=self.metrics
        )
        self.load_retry = retry or Retry(
            max_attempts=2,
            base_delay=1.0,
            max_delay=5.0,
            retry_on=(),
            retry_if=transient_load_error,
            name="model-load",
            metrics=self.metrics,
        )
        self.load_timeout = Timeout(load_timeout_s, "model-load", max_workers=2)
        self._reload_lock = threading.Lock()
        self.bundle: ModelBundle | None = None
        self.fallback = PropagationBaseline()
        self.fallback_conformal = None
        self.version_of, self.check_every_s, self.clock = version_of, check_every_s, clock
        self._versions: dict[str, str | None] = {}  # the registry version each address was loaded at
        self._next_check = clock() + check_every_s
        self.shadow: ModelBundle | None = None
        self._adopt(self._try_load(model_uri))
        self._adopt_shadow(self._try_load(shadow_uri))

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

    def _adopt_shadow(self, loaded: ModelBundle | None) -> None:
        if loaded is not None:
            self.shadow = loaded if loaded.gnn is not None else None

    def _registry_version(self, uri: str) -> str | None:
        """The version behind an alias, or None when it is no alias or the registry does not answer."""
        try:
            return self.registry_breaker.call(self.load_timeout.call, self.version_of, uri)
        except Exception as exc:  # noqa: BLE001 - the loaded model goes on answering
            log.warning("cannot look up the version of %s: %s", uri, exc)
            self.metrics.count("model.load", "version_check_failed")
            return None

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
        self._versions[uri] = self._registry_version(uri)
        if bundle.gnn is None:
            log.warning("bundle at %s has no graph model; the propagation baseline answers", uri)
            self.metrics.count("model.load", "no_graph_model")
        return bundle

    def maybe_reload(self) -> bool:
        """After a failed load, try again when the registry breaker allows it; otherwise look every check_every_s
        whether an alias names another version, and load that. True if a model came in."""
        due = self.clock() >= self._next_check
        if not (self.load_failed or due) or self.registry_breaker.state is BreakerState.OPEN:
            return False
        if not self._reload_lock.acquire(blocking=False):
            return False  # another request is already loading
        try:
            if not self.load_failed:
                return self._load_new_versions()
            self._adopt(self._try_load(self.model_uri))
        finally:
            self._reload_lock.release()
        if self.bundle is not None:
            self.metrics.count("model.load", "reloaded")
        return self.bundle is not None

    def _load_new_versions(self) -> bool:
        self._next_check = self.clock() + self.check_every_s
        changed = False
        for uri, adopt in ((self.model_uri, self._adopt), (self.shadow_uri, self._adopt_shadow)):
            version = self._registry_version(uri) if uri else None
            if version is None or version == self._versions.get(uri):
                continue
            loaded = self._try_load(uri)
            if loaded is not None:  # a version that does not load leaves the current model in place
                adopt(loaded)
                self.metrics.count("model.load", "new_version")
                log.info("%s now names version %s; loaded %s", uri, version, loaded.version)
                changed = True
        return changed

    def ready(self) -> bool:
        """A loaded model, or no model configured at all (the baseline is then the intended answer)."""
        return self.bundle is not None or not self.model_uri

    def describe(self) -> dict[str, Any]:
        return {
            "ready": self.ready(),
            "model_version": self.bundle.version if self.bundle else "propagation-baseline",
            "baseline": self.bundle is None,
            "shadow_version": self.shadow.version if self.shadow else None,
        }

    def _inputs(self, req: ForecastRequest) -> tuple[pd.DataFrame, pd.DataFrame, list[str]]:
        bad = sorted(set(req.horizons) - set(HORIZONS))
        if bad:
            raise ValueError(f"unsupported horizons {bad}; use {list(HORIZONS)}")
        legs = mask_after(pd.DataFrame([leg.model_dump() for leg in req.legs]), req.as_of)
        weather = weather_until(pd.DataFrame([w.model_dump() for w in req.weather]) if req.weather else None, req.as_of)
        cut = as_utc(req.as_of)
        targets = req.targets if req.targets is not None else legs.loc[legs["sched_dep"] > cut, "leg_id"].tolist()
        return legs, weather, targets

    def _score(
        self,
        bundle: ModelBundle | None,
        req: ForecastRequest,
        legs: pd.DataFrame,
        weather: pd.DataFrame,
        targets: list[str],
    ) -> dict[str, Any]:
        encoder = bundle.encoder if bundle is not None else FeatureEncoder()
        frame = encoder.leg_features(legs, weather, tuple(req.horizons), targets, req.as_of)
        if bundle is not None and len(frame):
            start = float(frame["t_min"].min()) - 60 * (bundle.seq_len + 1)
            table = encoder.airport_hours(legs, weather, start, float(frame["t_min"].max()))
            pred = bundle.predict("gnn", frame, table)
            version, baseline = bundle.version, False
        else:
            pred = self._baseline(frame)
            version, baseline = "propagation-baseline", True
        run_id = req.run_id or f"run-{uuid.uuid4().hex[:12]}"
        return self._payload(frame, pred, run_id, version, baseline, req.as_of)

    def forecast_snapshot(self, event: dict[str, Any]) -> dict[str, Any]:
        """delay.forecast.v1 for a network.snapshot.v1 event: the snapshot's feature rows scored as they are (the
        graph-builder already computed them at the snapshot time), under the snapshot's run_id."""
        contracts.validate(SNAPSHOT_TOPIC, event)
        started = time.perf_counter()
        self.maybe_reload()
        frame, graph_path = read_snapshot(event["lake_path"])
        bundle = self.bundle
        if bundle is not None and len(frame):
            pred = predict_from_graph(bundle, frame, graph_path)
            version, baseline = bundle.version, False
        else:
            pred = self._baseline(frame)
            version, baseline = "propagation-baseline", True
        payload = self._payload(frame, pred, str(event["run_id"]), version, baseline, event["as_of"])
        self.metrics.observe("forecast", time.perf_counter() - started)
        self.metrics.count(TOPIC, "baseline" if baseline else "ok")
        return payload

    def _baseline(self, frame: pd.DataFrame) -> np.ndarray:
        pred = self.fallback.predict(frame) if len(frame) else np.zeros((0, 3))
        if self.fallback_conformal is not None and len(frame):
            pred = self.fallback_conformal.apply(pred, frame["horizon_min"].to_numpy())
        return pred

    @staticmethod
    def _payload(
        frame: pd.DataFrame, pred: np.ndarray, run_id: str, version: str, baseline: bool, as_of: datetime | str
    ) -> dict[str, Any]:
        forecasts = [
            {
                "leg_id": str(leg),
                "horizon_min": int(h),
                "p10": round(float(p[0]), 2),
                "p50": round(float(p[1]), 2),
                "p90": round(float(p[2]), 2),
            }
            for leg, h, p in zip(frame["leg_id"], frame["horizon_min"], pred, strict=True)
        ]
        payload = {
            "event_id": str(uuid.uuid4()),
            "occurred_at": as_utc(as_of).isoformat(),
            "run_id": run_id,
            "model_version": version,
            "baseline": baseline,
            "forecasts": forecasts,
        }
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


def make_forecaster(settings: Settings) -> Forecaster:
    return Forecaster(
        settings.model_uri,
        settings.shadow_model_uri,
        load_timeout_s=settings.model_load_timeout_s,
        check_every_s=settings.model_check_s,
    )


class SnapshotConsumer:
    """network.snapshot.v1 in, delay.forecast.v1 out (one forecast per snapshot, keyed by its run_id)."""

    def __init__(self, forecaster: Forecaster, bus: Bus) -> None:
        self.forecaster, self.bus = forecaster, bus
        self.last_run_id: str | None = None

    def handle(self, topic: str, event: dict[str, Any]) -> dict[str, Any]:
        payload = self.forecaster.forecast_snapshot(event)
        out = self.bus.publish(TOPIC, payload["run_id"], payload)
        self.last_run_id = payload["run_id"]
        log.info(
            "forecast %s published: %d rows",
            payload["run_id"],
            len(payload["forecasts"]),
            extra={"run_id": payload["run_id"]},
        )
        return out


def create_app(
    settings: Settings | None = None,
    bus: Bus | None = None,
    forecaster: Forecaster | None = None,
    consumers: list[ConsumerRunner] | None = None,
) -> FastAPI:
    settings = settings or Settings()
    service = forecaster or make_forecaster(settings)
    runners = consumers or []
    app = base_app(
        "delay-forecaster",
        service.metrics,
        ready=lambda: service.ready() and runners_ready(runners),
        breakers=lambda: service.breakers,
        lifespan=consumer_lifespan(runners),
    )
    app.state.forecaster, app.state.consumers = service, runners

    @app.get("/model")
    def model() -> dict[str, Any]:
        out = service.describe()
        if runners:
            out["consumers"] = [r.status() for r in runners]
        return out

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


def build_consumers(
    forecaster: Forecaster, bus: Bus, env: dict[str, str] | None = None, consume: ConsumeFn | None = None
) -> list[ConsumerRunner]:
    handler = SnapshotConsumer(forecaster, bus)
    return kafka_consumers(
        "delay-forecaster",
        [("snapshots", group_id("delay-forecaster", env), [SNAPSHOT_TOPIC], handler.handle, {})],
        forecaster.metrics,
        env,
        consume,
    )


def build_default() -> FastAPI:
    """App factory for `crewops serve forecaster`: settings, the bus and the snapshot consumer from the environment."""
    from crewops.common.bus import bus_from_env

    settings, bus = Settings(), bus_from_env()
    service = make_forecaster(settings)
    return create_app(settings, bus, service, build_consumers(service, bus))
