# Author: Animesh Kumar Dubey
"""Deterministic tests for baseline ML scoring and input validation."""

import pytest

from app.risk import RiskFeatures, RiskScorer


def test_baseline_returns_probability_band_and_explanatory_codes():
    result = RiskScorer().predict(
        RiskFeatures(
            inventory_coverage_hours=3,
            supplier_delay_hours=48,
            carrier_delay_hours=12,
            warehouse_backlog_orders=2000,
            daily_demand_units=500,
        )
    )
    assert 0 <= result["risk_probability"] <= 1
    assert result["risk_band"] in {"low", "medium", "high"}
    assert {
        "low_inventory_coverage",
        "supplier_delay",
        "carrier_delay",
        "warehouse_backlog",
    } <= set(result["reason_codes"])


@pytest.mark.parametrize(
    "field,value",
    [
        ("inventory_coverage_hours", -1),
        ("supplier_delay_hours", float("nan")),
        ("carrier_delay_hours", float("inf")),
        ("warehouse_backlog_orders", 10_000_001),
        ("daily_demand_units", -4),
    ],
)
def test_bad_features_are_rejected(field, value):
    values = {
        "inventory_coverage_hours": 48,
        "supplier_delay_hours": 0,
        "carrier_delay_hours": 0,
        "warehouse_backlog_orders": 5,
        "daily_demand_units": 10,
    }
    values[field] = value
    with pytest.raises(ValueError):
        RiskFeatures(**values).as_vector()
