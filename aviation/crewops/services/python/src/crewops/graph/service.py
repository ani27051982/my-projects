# Author: Animesh Kumar Dubey
"""graph-builder service: keeps live leg and weather state from the bus and, every SNAPSHOT_EVERY, writes a
graph snapshot to the lake and announces it on network.snapshot.v1.

- In: flight.status.v1 and wx.observation.v1. With KAFKA_BOOTSTRAP set they are read from the start of the topics in
  a consumer group of this process's own, without commits: the state lives in memory, so a restarted service reads
  it back from Kafka (7 days are kept). Legs and weather older than two days are dropped at each snapshot. For
  local runs the state is seeded from the simulated airline in crewops.data.network_sim, and events can be posted
  over HTTP.
- Clock: with the simulated seed, a clock that starts on the simulated day; otherwise event time, the newest
  occurred_at seen on the feed (wall-clock time until the first event), so a replayed day is snapshotted at its
  own time and a live feed at about now.
- Out: <LAKE_URI>/snapshots/<run_id>/{legs.parquet, graph.pt}, then network.snapshot.v1. The event is built only
  after both files are written (write_snapshot), so a consumer never sees half a snapshot.
- A failed cycle is logged and counted; the next cycle carries on. Overlapping cycles are skipped, not queued.
- Features are leak-free at the snapshot time: actual times later than as_of are blanked (LegState.known_at), and a
  leg whose horizon is still ahead is seen from as_of. The forecaster encodes the leg features again with its
  model's own statistics, and scales the airport-hour sequences, which the graph file holds as raw values.
  ENCODER_PATH (an encoder JSON saved with a model bundle) replaces the statistics fitted on the snapshot itself.

    SNAPSHOT_EVERY=15m (30s, 5m, seconds; 0 = off)  HORIZON_HOURS=6  LAKE_URI  ENCODER_PATH
    SIM_SEED=7  SIM_SEED_STATE=1 (default when KAFKA_BOOTSTRAP is unset)
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi import Body, FastAPI, HTTPException
from jsonschema import ValidationError

from crewops.common import contracts
from crewops.common.bus import Bus, MemoryBus, envelope
from crewops.common.config import parse_duration
from crewops.common.consumers import (
    ConsumeFn,
    ConsumerRunner,
    broadcast_group,
    consumer_lifespan,
    kafka_consumers,
    runners_ready,
)
from crewops.common.logs import correlation
from crewops.common.telemetry import Metrics
from crewops.common.web import base_app
from crewops.graph.features import HORIZONS, FeatureEncoder
from crewops.graph.snapshot import SnapshotBuilder, write_snapshot
from crewops.graph.state import LegState, as_utc

log = logging.getLogger(__name__)
TOPIC = "network.snapshot.v1"
IN_TOPICS = ("flight.status.v1", "wx.observation.v1")
SEQ_LEN = 6
KEEP = pd.Timedelta(days=2)  # older legs and weather no longer matter to a six-hour forecast


@cache
def _icao_to_iata() -> dict[str, str]:
    from crewops.data import airports

    return {v["icao"]: k for k, v in airports._iata().items() if v.get("icao")}


def station_code(station: str) -> str:
    """Leg rows use IATA codes; METAR stations are ICAO. Map KATL -> ATL so weather joins the legs."""
    return _icao_to_iata().get(station, station) if len(station) == 4 else station


class GraphBuilder:
    """One snapshot per call to `build`; thread-safe against events arriving while it builds."""

    def __init__(
        self,
        bus: Bus,
        lake_dir: str | Path,
        horizon_hours: float = 6.0,
        encoder: FeatureEncoder | None = None,
        metrics: Metrics | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        seq_len: int = SEQ_LEN,
    ) -> None:
        self.bus = bus
        self.lake_dir = Path(lake_dir)
        self.horizon_hours = horizon_hours
        self.encoder = encoder
        self.metrics = metrics or Metrics("graph-builder")
        self.clock = clock
        self.seq_len = seq_len
        self.state = LegState()
        self._lock = threading.Lock()
        self._building = threading.Lock()
        self.last_event: dict[str, Any] | None = None
        self.last_error: str | None = None
        self.last_skip: str | None = None
        self.cycles = self.failures = self.skipped = 0
        self.event_time: pd.Timestamp | None = None

    # Events ---------------------------------------------------------------------------------------------
    def handle(self, topic: str, event: dict[str, Any]) -> None:
        if topic == "wx.observation.v1":
            event = {**event, "station": station_code(str(event["station"]))}
        with self._lock:
            self.state.handle(topic, event)
            stamp = event.get("occurred_at")
            if stamp:
                at = as_utc(stamp)
                if self.event_time is None or at > self.event_time:
                    self.event_time = at
        self.metrics.count(topic, "applied")

    def event_clock(self) -> datetime:
        """The newest event time seen on the feed, or wall-clock time before the first event."""
        return self.event_time.to_pydatetime() if self.event_time is not None else datetime.now(UTC)

    def subscribe(self, bus: Any) -> None:
        for topic in IN_TOPICS:
            bus.subscribe(topic, lambda event, t=topic: self.handle(t, event))

    def seed(self, legs: pd.DataFrame, weather: pd.DataFrame | None = None) -> None:
        with self._lock:
            self.state.load(legs)
            if weather is not None:
                for obs in weather.to_dict("records"):
                    self.state.add_weather({**obs, "station": station_code(str(obs["station"]))})

    # Snapshot -------------------------------------------------------------------------------------------
    def _inputs(self, as_of: pd.Timestamp) -> tuple[pd.DataFrame, pd.DataFrame, list[str]]:
        with self._lock:
            self.state.prune(min(as_of, as_utc(self.clock())) - KEEP)
            legs, weather = self.state.known_at(as_of)
        end = as_of + pd.Timedelta(hours=self.horizon_hours)
        targets = legs.loc[(legs["sched_dep"] > as_of) & (legs["sched_dep"] <= end), "leg_id"].astype(str).tolist()
        return legs, weather, targets

    def build(self, as_of: datetime | str | None = None) -> dict[str, Any] | None:
        """Write one snapshot and publish network.snapshot.v1; None when there was nothing to do."""
        if not self._building.acquire(blocking=False):
            self._skip("a snapshot is already being built")
            return None
        try:
            return self._build(as_utc(as_of if as_of is not None else self.clock()))
        finally:
            self._building.release()

    def _skip(self, reason: str) -> None:
        self.skipped += 1
        self.last_skip = reason
        self.metrics.count(TOPIC, "skipped")
        log.info("snapshot skipped: %s", reason)

    def _build(self, as_of: pd.Timestamp) -> dict[str, Any] | None:
        started = time.perf_counter()
        legs, weather, targets = self._inputs(as_of)
        if not targets:
            self._skip(f"no legs depart within {self.horizon_hours:g}h of {as_of.isoformat()}")
            return None
        encoder = self.encoder or FeatureEncoder()
        frame = encoder.leg_features(legs, weather, HORIZONS, targets, as_of)
        table = encoder.airport_hours(
            legs, weather, float(frame["t_min"].min()) - 60 * (self.seq_len + 1), float(frame["t_min"].max())
        )
        if self.encoder is None:
            encoder.fit(frame)
        # The airport-hour sequences stay raw: only the forecaster knows the statistics its model was trained with.
        graph = SnapshotBuilder(replace(encoder, ah_mean=[], ah_std=[]), seq_len=self.seq_len).build(frame, table)
        run_id = f"snap-{as_of:%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:6]}"
        event = write_snapshot(graph, frame, self.lake_dir, run_id, as_of.to_pydatetime())
        published = self.bus.publish(TOPIC, run_id, event)
        seconds = time.perf_counter() - started
        self.cycles += 1
        self.last_event, self.last_error = published, None
        self.metrics.observe("snapshot", seconds)
        self.metrics.set("snapshot_legs", event["legs"])
        self.metrics.count(TOPIC)
        log.info(
            "snapshot %s written: %d legs, %d rows in %.2fs",
            run_id,
            event["legs"],
            len(frame),
            seconds,
            extra={"run_id": run_id, "lake_path": event["lake_path"]},
        )
        return published

    def cycle(self) -> dict[str, Any] | None:
        """One scheduled cycle: never raises, so a bad cycle does not stop the loop."""
        with correlation(f"graph-cycle-{uuid.uuid4().hex[:12]}"):
            try:
                return self.build()
            except Exception as exc:  # noqa: BLE001 - logged and counted; the next cycle carries on
                self.failures += 1
                self.last_error = f"{type(exc).__name__}: {exc}"[:300]
                self.metrics.count(TOPIC, "failed")
                log.exception("snapshot cycle failed")
                return None

    def status(self) -> dict[str, Any]:
        with self._lock:
            legs, stations = len(self.state), len(self.state.weather())
        return {
            "legs": legs,
            "weather_rows": stations,
            "cycles": self.cycles,
            "failures": self.failures,
            "skipped": self.skipped,
            "last_skip": self.last_skip,
            "last_error": self.last_error,
            "last_run_id": self.last_event["run_id"] if self.last_event else None,
            "event_time": self.event_time.isoformat() if self.event_time is not None else None,
            "horizon_hours": self.horizon_hours,
            "fitted_encoder": self.encoder is not None,
        }


class SnapshotLoop:
    """Runs builder.cycle every `every` seconds on a daemon thread (0 = off). The first cycle runs after
    `every`, not at start, so a restart storm does not write a burst of snapshots."""

    def __init__(self, builder: GraphBuilder, every: float) -> None:
        self.builder = builder
        self.every = every
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> bool:
        if self.every <= 0 or self.running:
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="snapshot-loop", daemon=True)
        self._thread.start()
        log.info("snapshot loop started: every %gs", self.every)
        return True

    def _run(self) -> None:
        while not self._stop.wait(self.every):
            self.builder.cycle()

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None


def create_app(builder: GraphBuilder, every: float = 0.0, consumers: list[ConsumerRunner] | None = None) -> FastAPI:
    """`consumers` (the Kafka consumer in production) start and stop with the app. Ready when the consumer runs
    (it may not have seen an event yet), or, without one, once the state holds legs."""
    loop = SnapshotLoop(builder, every)
    runners = consumers or []
    lifespan = consumer_lifespan(runners, on_start=loop.start, on_stop=loop.stop)

    def ready() -> bool:
        return runners_ready(runners) if runners else len(builder.state) > 0

    app = base_app("graph-builder", builder.metrics, ready=ready, lifespan=lifespan)
    app.state.builder, app.state.loop, app.state.consumers = builder, loop, runners

    @app.get("/state")
    def state() -> dict[str, Any]:
        return {
            **builder.status(),
            "snapshot_every_s": every,
            "loop_running": loop.running,
            "consumers": [r.status() for r in runners],
        }

    @app.post("/snapshots")
    def snapshot_now(as_of: datetime | None = None) -> dict[str, Any]:
        """Build a snapshot now (as_of defaults to the builder's clock)."""
        event = builder.build(as_of)
        if event is None:
            raise HTTPException(409, builder.last_skip or "no snapshot built")
        return event

    @app.get("/snapshots/latest")
    def latest() -> dict[str, Any]:
        if builder.last_event is None:
            raise HTTPException(404, "no snapshot yet")
        return builder.last_event

    @app.post("/events/{topic}")
    def post_event(topic: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        """Feed one flight.status.v1 or wx.observation.v1 event (local runs and tests; production uses Kafka)."""
        if topic not in IN_TOPICS:
            raise HTTPException(404, f"unknown topic {topic}; use one of {list(IN_TOPICS)}")
        event = envelope(body)
        try:
            contracts.validate(topic, event)
        except ValidationError as exc:
            raise HTTPException(422, exc.message) from exc
        builder.handle(topic, event)
        return {"accepted": True, "legs": len(builder.state)}

    return app


# Wiring -------------------------------------------------------------------------------------------------------
def sim_clock(start: datetime, real: Callable[[], float] = time.time) -> Callable[[], datetime]:
    """A clock that starts at `start` and moves with real time (the simulated day has fixed dates)."""
    origin = real()
    return lambda: start + pd.Timedelta(seconds=real() - origin)


def seed_from_sim(builder: GraphBuilder, seed: int = 7) -> datetime:
    """Load three simulated days (actual times on days 0 and 1) and their weather; returns a good as_of."""
    from crewops.data.network_sim import NetworkConfig, build_network, observations, simulate_day

    net = build_network(NetworkConfig(seed=seed, days=3))
    builder.seed(net.legs)
    for index in (0, 1):
        day = simulate_day(net, index)
        builder.seed(day.actual, observations(day.weather, seed=seed + index))
    return datetime.combine(net.day(1), datetime.min.time(), UTC) + pd.Timedelta(hours=15)


def load_encoder(path: str) -> FeatureEncoder | None:
    if not path:
        return None
    doc = json.loads(Path(path).read_text())
    return FeatureEncoder.from_dict(doc.get("encoder", doc))


def build_builder(env: dict[str, str] | None = None, bus: Bus | None = None) -> tuple[GraphBuilder, float]:
    from crewops.common.config import Settings

    env = dict(os.environ) if env is None else env
    every = parse_duration(env.get("SNAPSHOT_EVERY"), default=15 * 60)
    builder = GraphBuilder(
        bus if bus is not None else MemoryBus(),
        env.get("LAKE_URI") or Settings().lake_uri,
        horizon_hours=float(env.get("HORIZON_HOURS", "6")),
        encoder=load_encoder(env.get("ENCODER_PATH", "")),
    )
    if env.get("SIM_SEED_STATE", "1" if not env.get("KAFKA_BOOTSTRAP") else "0") == "1":
        start = seed_from_sim(builder, int(env.get("SIM_SEED", "7")))
        builder.clock = sim_clock(start)
    else:
        builder.clock = builder.event_clock
    return builder, every


def build_consumers(
    builder: GraphBuilder, env: dict[str, str] | None = None, consume: ConsumeFn | None = None
) -> list[ConsumerRunner]:
    return kafka_consumers(
        "graph-builder",
        [("feed", broadcast_group("graph-builder"), list(IN_TOPICS), builder.handle, {"commit": False})],
        builder.metrics,
        env,
        consume,
    )


def build_default() -> FastAPI:  # pragma: no cover - wiring for `crewops serve graph-builder`
    from crewops.common.bus import bus_from_env

    builder, every = build_builder(bus=bus_from_env())
    return create_app(builder, every, build_consumers(builder))
