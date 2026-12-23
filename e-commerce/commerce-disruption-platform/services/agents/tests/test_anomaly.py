# Author: Animesh Kumar Dubey
"""IsolationForest anomaly detector: features, bounded state and scoring."""

from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from sklearn.ensemble import IsolationForest

from app.anomaly import (
    FEATURE_NAMES,
    FIRST_SEEN_MINUTES,
    AnomalyDetector,
    CompactForest,
    feature_vector,
    generate_normal_traffic,
)

START = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)


def observe(detector, event_id, *, minutes=0, tenant="t1", entity="e1", kind="supplier_delay"):
    return detector.observe(
        tenant,
        event_id,
        "supplier",
        kind,
        entity,
        "Supplier delay",
        START + timedelta(minutes=minutes),
    )


def test_feature_vector_layout_and_unknown_categories():
    row = feature_vector(3, 20_000, 14, 9_999, "carrier", "carrier_outage")
    assert len(row) == len(FEATURE_NAMES)
    assert row[:4] == [3.0, FIRST_SEEN_MINUTES, 14.0, 4_000.0]
    assert row[FEATURE_NAMES.index("source_carrier")] == 1.0
    assert row[FEATURE_NAMES.index("type_carrier_outage")] == 1.0
    unknown = feature_vector(0, 5, 1, 10, "pos", "flood")
    assert sum(unknown[4:]) == 0.0


def test_window_counts_same_type_in_the_last_hour_and_entity_gaps():
    detector = AnomalyDetector()
    first = observe(detector, "a")
    assert first[0] == 0 and first[1] == FIRST_SEEN_MINUTES
    second = observe(detector, "b", minutes=30)
    assert second[0] == 1 and second[1] == pytest.approx(30)
    other_type = observe(detector, "c", minutes=31, kind="carrier_outage", entity="e2")
    assert other_type[0] == 0
    later = observe(detector, "d", minutes=80)
    assert later[0] == 1  # Only "b" is within the hour before "d"; "a" is 80 minutes old.
    assert later[1] == pytest.approx(50)
    out_of_order = observe(detector, "e", minutes=10)
    assert out_of_order[0] == 1  # "a"; later events do not count as "before" it.
    assert out_of_order[1] == pytest.approx(70)


def test_replayed_event_ids_are_not_counted_twice():
    detector = AnomalyDetector()
    first = observe(detector, "same")
    assert observe(detector, "same", minutes=5) == first
    assert observe(detector, "next", minutes=6)[0] == 1


def test_naive_timestamps_are_treated_as_utc():
    detector = AnomalyDetector()
    row = detector.observe("t", "n", "order", "carrier_outage", "x", "s", datetime(2026, 1, 1, 23))
    assert row[2] == 23.0


def test_state_is_bounded_per_tenant_entity_and_window():
    detector = AnomalyDetector(max_tenants=2, window_size=3, max_entities=2)
    for index in range(5):
        observe(detector, f"w{index}", minutes=index, entity=f"e{index}")
    state = detector._tenants["t1"]
    assert len(state.window) == 3
    assert len(state.entities) == 2
    assert len(state.seen_events) == 3
    observe(detector, "x", tenant="t2")
    observe(detector, "y", tenant="t3")
    assert detector.tracked_tenants() == 2
    assert "t1" not in detector._tenants


def test_scores_are_in_range_and_bursts_are_flagged():
    detector = AnomalyDetector()
    normal = detector.assess(
        "t", "n1", "supplier", "supplier_delay", "s-1", "Supplier delayed by a day. " * 6, START
    )
    assert 0.0 <= normal["score"] <= 1.0
    assert normal["is_anomaly"] is False
    assert normal["model"] == "isolation-forest-synthetic-v1"
    night = START.replace(hour=3)
    for index in range(40):
        burst = detector.assess(
            "t", f"b{index}", "carrier", "carrier_outage", f"c{index}", "x", night
        )
    assert burst["is_anomaly"] is True
    assert burst["score"] > normal["score"]


def test_false_positive_rate_on_fresh_normal_traffic_is_low():
    detector = AnomalyDetector()
    results = [detector._forest.score(row) for row in generate_normal_traffic(1_000, seed=99)]
    assert np.mean([unusual for _, unusual in results]) < 0.05
    assert all(0 <= score <= 1 for score, _ in results)


def test_the_compact_forest_scores_like_scikit_learn():
    normal = generate_normal_traffic(1_000, seed=3)
    strange = np.random.default_rng(4).permuted(normal * 3, axis=0)
    # Small trees, so that some leaves hold one, two and many rows.
    forest = IsolationForest(n_estimators=25, max_samples=64, contamination=0.05, random_state=1)
    forest.fit(normal)
    compact = CompactForest(forest)
    rows = np.vstack([normal, strange])
    results = [compact.score(row) for row in rows]
    np.testing.assert_allclose([score for score, _ in results], -forest.score_samples(rows))
    assert [unusual for _, unusual in results] == list(forest.predict(rows) == -1)


def test_custom_training_rows_are_supported():
    rows = generate_normal_traffic(300, seed=5)
    detector = AnomalyDetector(training_rows=rows, contamination=0.05)
    assert 0 < np.mean([detector._forest.score(row)[1] for row in rows]) < 0.2
