# Author: Animesh Kumar Dubey
"""IsolationForest anomaly detection over the operational event stream.

Per event the detector derives: how many events of the same tenant and disruption type arrived
in the hour before it (from a bounded in-memory sliding window per tenant), minutes since the
previous event for the same entity, hour of day (UTC), summary length, and one-hot source and
disruption type. The forest is trained on seeded synthetic "normal" traffic, so scores show how
unusual an event looks against that baseline; they are a triage hint, not a verdict.

State is per process and bounded: at most ``max_tenants`` tenants (least recently seen are
evicted), ``window_size`` recent events and ``max_entities`` entities per tenant. Replays of an
``event_id`` already seen are scored without being counted twice.
"""

from __future__ import annotations

import threading
from collections import OrderedDict, deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

import numpy as np
from sklearn.ensemble import IsolationForest

SOURCES = ("order", "inventory", "warehouse", "carrier", "supplier")
DISRUPTION_TYPES = ("supplier_delay", "carrier_outage", "warehouse_backlog", "inventory_shortage")
WINDOW_SECONDS = 3_600.0
FIRST_SEEN_MINUTES = 10_080.0  # One week stands in for "never seen this entity before".
MAX_SUMMARY_CHARS = 4_000
ANOMALY_MODEL_NAME = "isolation-forest-synthetic-v1"
ANOMALY_SEED = 8_675_309
FEATURE_NAMES = (
    "events_last_hour_same_type",
    "minutes_since_entity_event",
    "hour_of_day",
    "summary_length",
    *(f"source_{name}" for name in SOURCES),
    *(f"type_{name}" for name in DISRUPTION_TYPES),
)
# Sources that usually report each disruption type, for realistic synthetic traffic.
_TYPICAL_SOURCE = {
    "supplier_delay": ("supplier", "inventory"),
    "carrier_outage": ("carrier", "order"),
    "warehouse_backlog": ("warehouse", "order"),
    "inventory_shortage": ("inventory", "supplier"),
}


def _utc(moment: datetime) -> datetime:
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def feature_vector(
    events_last_hour: float,
    minutes_since_entity: float,
    hour_of_day: float,
    summary_length: float,
    source: str,
    disruption_type: str,
) -> list[float]:
    """One row in FEATURE_NAMES order; unknown categories get an all-zero one-hot block."""
    return [
        float(min(events_last_hour, 10_000)),
        float(min(max(minutes_since_entity, 0.0), FIRST_SEEN_MINUTES)),
        float(hour_of_day),
        float(min(summary_length, MAX_SUMMARY_CHARS)),
        *(1.0 if source == name else 0.0 for name in SOURCES),
        *(1.0 if disruption_type == name else 0.0 for name in DISRUPTION_TYPES),
    ]


def generate_normal_traffic(count: int = 4_000, seed: int = ANOMALY_SEED) -> np.ndarray:
    """Seeded synthetic rows that look like ordinary operational traffic."""
    random = np.random.default_rng(seed)
    hours = np.arange(24)
    weights = np.where((hours >= 6) & (hours <= 21), 3.0, 0.6)
    type_index = random.integers(len(DISRUPTION_TYPES), size=count)
    typical = np.array(
        [[SOURCES.index(name) for name in _TYPICAL_SOURCE[t]] for t in DISRUPTION_TYPES]
    )
    draw = random.random(count)
    source_index = np.where(
        draw < 0.7,
        typical[type_index, 0],
        np.where(draw < 0.91, typical[type_index, 1], random.integers(len(SOURCES), size=count)),
    )
    minutes = np.where(
        random.random(count) < 0.25,
        FIRST_SEEN_MINUTES,
        np.clip(random.lognormal(np.log(240), 1.0, count), 1, FIRST_SEEN_MINUTES),
    )
    numeric = np.column_stack(
        [
            random.poisson(1.5, count),
            minutes,
            random.choice(hours, size=count, p=weights / weights.sum()),
            np.clip(random.normal(160, 70, count), 15, 900),
        ]
    )
    return np.hstack(
        [
            numeric,
            np.eye(len(SOURCES))[source_index],
            np.eye(len(DISRUPTION_TYPES))[type_index],
        ]
    )


class CompactForest:
    """The scores of a fitted IsolationForest, for one event at a time.

    scikit-learn prepares every call for thousands of rows, which costs about ten milliseconds.
    Intake asks about a single event, up to 150 times a second. Here all trees stand in one set of
    arrays, and the event walks down all of them together.
    """

    def __init__(self, forest: IsolationForest) -> None:
        trees = [tree.tree_ for tree in forest.estimators_]
        starts = np.cumsum([0, *(tree.node_count for tree in trees)])
        self._roots = starts[:-1]
        self._feature = np.concatenate([tree.feature for tree in trees])
        self._threshold = np.concatenate([tree.threshold for tree in trees])
        self._leaf = np.concatenate([tree.children_left for tree in trees]) < 0
        children = [
            np.stack([tree.children_left, tree.children_right], axis=1) + start
            for tree, start in zip(trees, starts, strict=False)
        ]
        self._children = np.concatenate(children)
        # How far down each node is, plus the usual correction for the rows that ended there.
        self._path = np.concatenate(
            [tree.compute_node_depths() - 1 + _average_path(tree.n_node_samples) for tree in trees]
        )
        self._scale = len(trees) * float(_average_path(np.array([forest.max_samples_]))[0])
        self._limit = -float(forest.offset_)

    def score(self, row: Sequence[float]) -> tuple[float, bool]:
        """The anomaly score in [0, 1], and whether it is over the forest's own limit."""
        values = np.asarray(row, dtype=np.float32)
        nodes = self._roots
        while not self._leaf[nodes].all():
            right = values[self._feature[nodes]] > self._threshold[nodes]
            nodes = np.where(self._leaf[nodes], nodes, self._children[nodes, right.astype(int)])
        score = float(2.0 ** (-self._path[nodes].sum() / self._scale))
        return min(max(score, 0.0), 1.0), score > self._limit


def _average_path(samples: np.ndarray) -> np.ndarray:
    """Average length of a failed search in a binary search tree, as in the original paper."""
    samples = np.asarray(samples, dtype=float)
    many = np.maximum(samples, 3.0)
    length = 2.0 * (np.log(many - 1.0) + np.euler_gamma) - 2.0 * (many - 1.0) / many
    return np.where(samples <= 1, 0.0, np.where(samples == 2, 1.0, length))


_FOREST_CACHE: dict[float, CompactForest] = {}
_FOREST_LOCK = threading.Lock()


def _fit_forest(rows: np.ndarray, contamination: float) -> CompactForest:
    forest = IsolationForest(n_estimators=150, contamination=contamination, random_state=11)
    return CompactForest(forest.fit(rows))


def _default_forest(contamination: float) -> CompactForest:
    """Fit the synthetic baseline once per process and contamination level."""
    with _FOREST_LOCK:
        if contamination not in _FOREST_CACHE:
            _FOREST_CACHE[contamination] = _fit_forest(generate_normal_traffic(), contamination)
        return _FOREST_CACHE[contamination]


@dataclass
class _TenantState:
    window: deque = field(default_factory=deque)  # (timestamp, disruption_type)
    entities: OrderedDict = field(default_factory=OrderedDict)  # entity_id -> timestamp
    seen_events: OrderedDict = field(default_factory=OrderedDict)  # event_id -> features


class AnomalyDetector:
    """Scores events in [0, 1]; ``is_anomaly`` uses the forest's learned threshold."""

    model_name = ANOMALY_MODEL_NAME

    def __init__(
        self,
        *,
        contamination: float = 0.01,
        max_tenants: int = 10_000,
        window_size: int = 1_000,
        max_entities: int = 5_000,
        training_rows: np.ndarray | None = None,
    ) -> None:
        self._forest = (
            _default_forest(contamination)
            if training_rows is None
            else _fit_forest(training_rows, contamination)
        )
        self._max_tenants = max_tenants
        self._window_size = window_size
        self._max_entities = max_entities
        self._tenants: OrderedDict[str, _TenantState] = OrderedDict()
        self._lock = threading.Lock()

    def _tenant(self, tenant_id: str) -> _TenantState:
        state = self._tenants.get(tenant_id)
        if state is None:
            state = self._tenants[tenant_id] = _TenantState()
            while len(self._tenants) > self._max_tenants:
                self._tenants.popitem(last=False)
        self._tenants.move_to_end(tenant_id)
        return state

    def observe(
        self,
        tenant_id: str,
        event_id: str,
        source: str,
        disruption_type: str,
        entity_id: str,
        summary: str,
        occurred_at: datetime,
    ) -> list[float]:
        """Record the event in the tenant's window and return its feature row."""
        moment = _utc(occurred_at)
        timestamp = moment.timestamp()
        with self._lock:
            state = self._tenant(tenant_id)
            if event_id in state.seen_events:
                return list(state.seen_events[event_id])
            recent = sum(
                1
                for seen_at, seen_type in state.window
                if seen_type == disruption_type and 0 <= timestamp - seen_at <= WINDOW_SECONDS
            )
            previous = state.entities.get(entity_id)
            minutes = FIRST_SEEN_MINUTES if previous is None else abs(timestamp - previous) / 60.0
            row = feature_vector(
                recent,
                minutes,
                moment.hour,
                len(summary),
                source,
                disruption_type,
            )
            state.window.append((timestamp, disruption_type))
            while len(state.window) > self._window_size:
                state.window.popleft()
            newest = timestamp if previous is None else max(previous, timestamp)
            state.entities[entity_id] = newest
            state.entities.move_to_end(entity_id)
            while len(state.entities) > self._max_entities:
                state.entities.popitem(last=False)
            state.seen_events[event_id] = tuple(row)
            while len(state.seen_events) > self._window_size:
                state.seen_events.popitem(last=False)
            return row

    def assess(
        self,
        tenant_id: str,
        event_id: str,
        source: str,
        disruption_type: str,
        entity_id: str,
        summary: str,
        occurred_at: datetime,
    ) -> dict[str, object]:
        row = self.observe(
            tenant_id, event_id, source, disruption_type, entity_id, summary, occurred_at
        )
        score, unusual = self._forest.score(row)
        return {
            "score": round(score, 4),
            "is_anomaly": unusual,
            "model": self.model_name,
        }

    def tracked_tenants(self) -> int:
        return len(self._tenants)
