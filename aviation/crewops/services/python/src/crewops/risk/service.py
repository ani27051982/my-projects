"""risk-engine: delay forecasts in, crews at risk out (risk.items.v1 and the Redis risk board).

- Kafka (KAFKA_BOOTSTRAP set): consumes delay.forecast.v1 in group `risk-engine` (the group KEDA scales on) and,
  in a group of its own per replica, flight.status.v1 for the actual departure delays known so far and
  roster.changed.v1 to keep the crew world in step with roster-service (crewops.data.roster_sync). Forecasts are
  debounced (RISK_DEBOUNCE_S quiet, RISK_MAX_WAIT_S at most), so a burst of forecasts makes one Monte Carlo run,
  on the newest forecast with every leg of its day that has already departed pinned to its actual delay. A leg is
  scored with the horizon that covers it at the forecast's time (occurred_at).
- HTTP: POST /runs scores one delay.forecast.v1 body now; the body must carry occurred_at.
Every published run also stores the forecast it scored under risk:forecast:{runId}, before the risk items go out, so
recovery-solver plans against the same delays the risk items came from.
"""

# Author: Animesh Kumar Dubey
from __future__ import annotations

import json
import logging
import os
import threading
import uuid
from collections import OrderedDict
from typing import Any

import pandas as pd
from fastapi import Body, FastAPI, HTTPException
from jsonschema import ValidationError

from crewops.common import contracts
from crewops.common.consumers import (
    ConsumeFn,
    ConsumerRunner,
    Debouncer,
    broadcast_group,
    consumer_lifespan,
    group_id,
    kafka_consumers,
    runners_ready,
)
from crewops.common.http_guards import LoadShedder, PriorityRules, shedder_from_env
from crewops.common.telemetry import Metrics
from crewops.common.web import base_app
from crewops.data.roster_sync import TOPIC as ROSTER_TOPIC
from crewops.data.roster_sync import RosterSync, engine_lock
from crewops.graph.features import HORIZONS
from crewops.risk.engine import RiskEngine, forecast_time_s
from crewops.risk.publisher import BOARD_TTL_S, RiskPublisher, jittered, read_latest

log = logging.getLogger(__name__)
FORECAST_TOPIC = "delay.forecast.v1"
STATUS_TOPIC = "flight.status.v1"
MAX_ACTUALS = 50_000


def forecast_key(run_id: str) -> str:
    return f"risk:forecast:{run_id}"


def read_forecast(redis: Any, run_id: str) -> dict[str, Any] | None:
    """The forecast a published risk run scored (risk:forecast:{runId}), or None."""
    raw = redis.get(forecast_key(run_id))
    if raw is None:
        return None
    return json.loads(raw.decode() if isinstance(raw, bytes) else raw)


# Under overload the board reads (cheap, repeatable, cached by clients) go first; a run is NORMAL.
SHED_RULES = PriorityRules(low=[("GET", r"^/")])
DEFAULT_MAX_CONCURRENCY = 32


class RiskService:
    def __init__(self, engine: RiskEngine, publisher: RiskPublisher) -> None:
        self.engine = engine
        self.publisher = publisher

    def handle_forecast(self, event: dict[str, Any]) -> dict[str, Any]:
        """Bus handler for delay.forecast.v1: score the run and publish it."""
        contracts.validate(FORECAST_TOPIC, event)
        with engine_lock(self.engine):  # roster changes from roster.changed.v1 wait for the run
            run = self.engine.run(event, run_time_s=forecast_time_s(event))
        self.publisher.metrics.observe("run", run.elapsed_s)
        if self.publisher.in_budget(run) and self.publisher.redis is not None:
            # First, because a scenario opened from the risk items asks the solver for plans at once.
            self.publisher.redis.safe(
                "set", forecast_key(run.run_id), json.dumps(event), ex=jittered(BOARD_TTL_S, self.publisher.rng)
            )
        published = self.publisher.publish(run)
        return {
            "run_id": run.run_id,
            "published": published is not None,
            "items": len(run.items),
            "clusters": {k: len(v) for k, v in run.clusters.items()},
            "elapsed_s": round(run.elapsed_s, 3),
        }


class RiskConsumer:
    """Bus side of the risk engine: keeps the actual departure delays from flight.status.v1 and runs the engine on
    the newest delay.forecast.v1 once the forecasts go quiet."""

    def __init__(
        self, service: RiskService, quiet_s: float = 5.0, max_wait_s: float = 30.0, max_actuals: int = MAX_ACTUALS
    ) -> None:
        self.service = service
        self.debouncer = Debouncer("risk-run", self.run, quiet_s, max_wait_s, metrics=service.publisher.metrics)
        self.actual: OrderedDict[str, float] = OrderedDict()
        self.max_actuals = max_actuals
        self.sync = RosterSync(service.engine)
        self._lock = threading.Lock()
        self.last: dict[str, Any] | None = None

    def handle(self, topic: str, event: dict[str, Any]) -> None:
        if topic == STATUS_TOPIC:
            self.observe(event)
        elif topic == ROSTER_TOPIC:
            self.sync.handle(topic, event)
        elif topic == FORECAST_TOPIC:
            contracts.validate(FORECAST_TOPIC, event)
            self.debouncer.offer("forecast", event)
        else:
            raise ValueError(f"risk-engine does not consume {topic}")

    def observe(self, event: dict[str, Any]) -> None:
        """Departure delay in minutes once a leg has departed; a cancelled leg is forgotten."""
        leg = str(event.get("leg_id", ""))
        if not leg:
            return
        if event.get("status") == "CANCELLED":
            with self._lock:
                self.actual.pop(leg, None)
            return
        if not event.get("act_dep") or not event.get("sched_dep"):
            return
        delay = (pd.Timestamp(event["act_dep"]) - pd.Timestamp(event["sched_dep"])).total_seconds() / 60.0
        with self._lock:
            self.actual[leg] = round(delay, 2)
            self.actual.move_to_end(leg)
            while len(self.actual) > self.max_actuals:
                self.actual.popitem(last=False)

    def merged(self, forecast: dict[str, Any]) -> dict[str, Any]:
        """The forecast with every departed leg of its own day pinned to its actual delay at every horizon."""
        with self._lock:
            actual = dict(self.actual)
        if not actual:
            return forecast
        legs = self.service.engine.table(self.service.engine.day_of(forecast)).index
        actual = {leg: delay for leg, delay in actual.items() if leg in legs}
        rows = [f for f in forecast.get("forecasts", []) if f["leg_id"] not in actual]
        rows += [
            {"leg_id": leg, "horizon_min": h, "p10": d, "p50": d, "p90": d}
            for leg, d in actual.items()
            for h in HORIZONS
        ]
        return {**forecast, "forecasts": rows}

    def run(self, key: str, forecast: dict[str, Any]) -> dict[str, Any]:
        result = self.service.handle_forecast(self.merged(forecast))
        self.last = result
        log.info(
            "risk run %s: %d items in %d clusters",
            result["run_id"],
            result["items"],
            len(result["clusters"]),
            extra={"run_id": result["run_id"]},
        )
        return result

    def status(self) -> dict[str, Any]:
        with self._lock:
            known = len(self.actual)
        return {
            "actual_delays": known,
            "debounce": self.debouncer.status(),
            "last_run": self.last,
            "roster": self.sync.status(),
        }


def create_app(
    engine: RiskEngine,
    publisher: RiskPublisher,
    metrics: Metrics | None = None,
    shedder: LoadShedder | None = None,
    consumer: RiskConsumer | None = None,
    consumers: list[ConsumerRunner] | None = None,
) -> FastAPI:
    service = consumer.service if consumer is not None else RiskService(engine, publisher)
    metrics = metrics or publisher.metrics
    shedder = shedder or shedder_from_env("risk-engine", DEFAULT_MAX_CONCURRENCY, metrics)
    runners = consumers or []
    lifespan = consumer_lifespan(
        runners,
        on_start=consumer.debouncer.start if consumer else None,
        on_stop=consumer.debouncer.stop if consumer else None,
    )
    app = base_app(
        "risk-engine",
        metrics,
        ready=lambda: runners_ready(runners),
        breakers=lambda: publisher.breakers,
        shedder=shedder,
        shed_rules=SHED_RULES,
        lifespan=lifespan,
    )
    app.state.service, app.state.consumer, app.state.consumers = service, consumer, runners

    @app.get("/consumer")
    def consumer_state() -> dict[str, Any]:
        if consumer is None:
            raise HTTPException(status_code=404, detail="no bus consumer (KAFKA_BOOTSTRAP unset)")
        return {**consumer.status(), "consumers": [r.status() for r in runners]}

    @app.post("/runs")
    def run(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        try:
            return service.handle_forecast({"event_id": str(uuid.uuid4()), **body})
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.message) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/board/latest")
    def latest() -> dict[str, Any]:
        if publisher.redis is None:
            raise HTTPException(status_code=503, detail="no board store")
        try:
            board = read_latest(publisher.redis)
        except Exception as exc:  # noqa: BLE001 - Redis down or its circuit open
            raise HTTPException(status_code=503, detail=f"board store unavailable: {exc}") from exc
        if board is None:
            raise HTTPException(status_code=404, detail="no board yet")
        return {**board, "stale": publisher.stale}

    return app


def build_consumers(
    consumer: RiskConsumer, env: dict[str, str] | None = None, consume: ConsumeFn | None = None
) -> list[ConsumerRunner]:
    """The forecast work queue (shared group, scaled by KEDA) and this replica's own state feed: flight status for
    the actual delays and roster changes for the crew world."""
    return kafka_consumers(
        "risk-engine",
        [
            ("forecasts", group_id("risk-engine", env), [FORECAST_TOPIC], consumer.handle, {}),
            ("state", broadcast_group("risk-engine"), [STATUS_TOPIC, ROSTER_TOPIC], consumer.handle, {"commit": False}),
        ],
        consumer.service.publisher.metrics,
        env,
        consume,
    )


def build_default(env: dict[str, str] | None = None, consume: ConsumeFn | None = None) -> FastAPI:
    """App factory for `crewops serve risk`: the simulated airline (SIM_SEED) until the roster store is wired,
    Redis from REDIS_URL behind a circuit breaker, Kafka (consumers and producer) when KAFKA_BOOTSTRAP is set."""
    env = dict(os.environ) if env is None else env
    engine, publisher = build_parts()
    consumer = RiskConsumer(
        RiskService(engine, publisher), float(env.get("RISK_DEBOUNCE_S", "5")), float(env.get("RISK_MAX_WAIT_S", "30"))
    )
    runners = build_consumers(consumer, env, consume)
    return create_app(engine, publisher, consumer=consumer if runners else None, consumers=runners)


def build_parts(redis_client: Any = None) -> tuple[RiskEngine, RiskPublisher]:
    from crewops.common.bus import bus_from_env
    from crewops.common.config import Settings
    from crewops.data.crews import build_world
    from crewops.data.network_sim import NetworkConfig, build_network

    settings = Settings()
    if redis_client is None:
        import redis

        redis_client = redis.Redis.from_url(settings.redis_url, socket_timeout=1)
    world = build_world(build_network(NetworkConfig(seed=int(os.environ.get("SIM_SEED", "7")), days=3)))
    engine = RiskEngine(world, paths=settings.paths, threshold=settings.risk_threshold)
    return engine, RiskPublisher(bus_from_env(), redis_client, metrics=Metrics("risk-engine"))
