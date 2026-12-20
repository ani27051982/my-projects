# Author: Animesh Kumar Dubey
"""Quantile forecaster: bounded inputs, ordered quantiles and plausible behaviour."""

import numpy as np
import pytest

from app.forecast import (
    HORIZON_HOURS,
    TARGETS,
    Forecaster,
    ForecastFeatures,
    generate_synthetic_forecast_data,
)


@pytest.fixture(scope="module")
def forecaster():
    model = Forecaster()
    model.warm_up()
    return model


def test_quantiles_are_ordered_and_bounded(forecaster):
    result = forecaster.predict(ForecastFeatures(on_hand_units=240, daily_demand_units=480))
    for target in TARGETS:
        band = result[target]
        assert 0 <= band["p10"] <= band["p50"] <= band["p90"]
    assert result["hours_until_stockout"]["p90"] <= HORIZON_HOURS
    assert result["stockout_within_horizon"] is True
    assert result["stockout_before_inbound"] is False
    assert result["model"] == "hgb-quantile-synthetic-v1"
    assert result["synthetic_training"] is True


def test_more_stock_and_early_inbound_push_stockout_later(forecaster):
    low = forecaster.predict(ForecastFeatures(on_hand_units=100, daily_demand_units=480))
    high = forecaster.predict(ForecastFeatures(on_hand_units=4_000, daily_demand_units=480))
    assert high["hours_until_stockout"]["p50"] > low["hours_until_stockout"]["p50"]
    resupplied = forecaster.predict(
        ForecastFeatures(
            on_hand_units=240, daily_demand_units=480, inbound_units=2_000, inbound_eta_hours=6
        )
    )
    assert resupplied["hours_until_stockout"]["p50"] > low["hours_until_stockout"]["p50"]


def test_late_inbound_is_flagged(forecaster):
    result = forecaster.predict(
        ForecastFeatures(
            on_hand_units=240,
            daily_demand_units=480,
            inbound_units=2_000,
            inbound_eta_hours=60,
            supplier_delay_hours=24,
        )
    )
    assert result["stockout_before_inbound"] is True


def test_carrier_delay_and_backlog_raise_expected_delay(forecaster):
    calm = forecaster.predict(ForecastFeatures(on_hand_units=5_000, daily_demand_units=100))
    stressed = forecaster.predict(
        ForecastFeatures(
            on_hand_units=5_000,
            daily_demand_units=100,
            carrier_delay_hours=48,
            warehouse_backlog_orders=4_000,
            warehouse_daily_capacity_orders=500,
        )
    )
    assert stressed["delivery_delay_hours"]["p50"] > calm["delivery_delay_hours"]["p50"] + 20


def test_zero_demand_never_stocks_out(forecaster):
    result = forecaster.predict(ForecastFeatures(on_hand_units=0, daily_demand_units=0))
    assert result["hours_until_stockout"] == {"p10": 720.0, "p50": 720.0, "p90": 720.0}
    assert result["stockout_within_horizon"] is False


def test_held_out_accuracy_is_reasonable(forecaster):
    matrix, targets = generate_synthetic_forecast_data(500, seed=11)
    predictions = forecaster.predict_matrix(matrix)
    stockout_mae = np.mean(np.abs(predictions["hours_until_stockout"][:, 1] - targets[:, 0]))
    delay_mae = np.mean(np.abs(predictions["delivery_delay_hours"][:, 1] - targets[:, 1]))
    assert stockout_mae < 60
    assert delay_mae < 15


def test_injected_models_are_used():
    class Constant:
        def __init__(self, value):
            self.value = value

        def predict(self, rows):
            return np.full(len(rows), self.value)

    models = {
        target: {0.1: Constant(9.0), 0.5: Constant(3.0), 0.9: Constant(5.0)} for target in TARGETS
    }
    result = Forecaster(models).predict(ForecastFeatures(on_hand_units=1, daily_demand_units=24))
    # Crossing quantiles are re-sorted so P10 <= P50 <= P90.
    assert result["delivery_delay_hours"] == {"p10": 3.0, "p50": 5.0, "p90": 9.0}


@pytest.mark.parametrize(
    "values",
    [
        {"on_hand_units": -1, "daily_demand_units": 1},
        {"on_hand_units": 1, "daily_demand_units": 1, "inbound_eta_hours": float("nan")},
        {"on_hand_units": 1, "daily_demand_units": 1, "carrier_delay_hours": 9_000},
        {"on_hand_units": 10_000_001, "daily_demand_units": 1},
    ],
)
def test_bad_features_are_rejected(values):
    with pytest.raises(ValueError):
        ForecastFeatures(**values).as_vector()
