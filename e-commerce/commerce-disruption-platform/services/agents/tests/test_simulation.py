# Author: Animesh Kumar Dubey
"""Deterministic recovery simulator, its HTTP endpoint and its use in analyses."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import app.simulation as simulation
from app.domain import SimulationRequest, SimulationResult
from app.main import app
from app.simulation import DigitalTwin, SkuTwin, build_twin, simulate
from tests.test_graph import ScriptedModel, run, sample_request

ACTIONS = ["reroute_inventory", "split_shipment", "substitute_sku", "hold_for_review"]
HEADERS = {"X-Service-Token": "unit-token"}


def scope(**overrides) -> SimulationRequest:
    values = {
        "tenant_id": "tenant-a",
        "event_id": "evt-100",
        "affected_skus": ["SKU-42", "SKU-7", "SKU-9"],
        "region": "west",
        "action_type": "reroute_inventory",
    }
    values.update(overrides)
    return SimulationRequest(**values)


def sku_twin(**overrides) -> SkuTwin:
    values = {
        "sku": "SKU-1",
        "stock_by_dc": {"DC-1": 10, "DC-2": 100, "DC-3": 300},
        "daily_demand": 40,
        "units_per_order": 2,
        "orders_at_risk": 100,
        "carrier_capacity_units": 150,
        "transfer_cost_per_unit": 2.0,
        "transfer_lead_hours": 20.0,
        "split_surcharge_per_order": 5.0,
        "direct_ship_lead_hours": 30.0,
        "substitute_sku": "SKU-1-ALT",
        "substitute_stock": 50,
        "substitution_cost_per_unit": 1.0,
        "substitute_lead_hours": 8.0,
        "delay_hours_before": 60.0,
    }
    values.update(overrides)
    return SkuTwin(**values)


@pytest.fixture
def fixed_twin(monkeypatch):
    def install(*twins: SkuTwin) -> None:
        monkeypatch.setattr(
            simulation, "build_twin", lambda tenant, event, skus: DigitalTwin("seed", twins)
        )

    return install


@pytest.mark.parametrize("action", ACTIONS)
def test_same_inputs_give_identical_results(action):
    assert simulate(scope(), action) == simulate(scope(), action)


def test_twin_depends_on_tenant_and_event_but_not_on_sku_order():
    first = build_twin("tenant-a", "evt-100", ["SKU-42", "SKU-7"])
    reordered = build_twin("tenant-a", "evt-100", ["SKU-7", "SKU-42", "SKU-7"])
    other_event = build_twin("tenant-a", "evt-101", ["SKU-42", "SKU-7"])
    other_tenant = build_twin("tenant-b", "evt-100", ["SKU-42", "SKU-7"])
    assert {item.sku: item for item in first.skus} == {item.sku: item for item in reordered.skus}
    assert len(reordered.skus) == 2
    assert first.skus != other_event.skus
    assert first.skus != other_tenant.skus
    assert first.seed_hex != other_event.seed_hex


def test_twin_values_stay_in_their_synthetic_ranges():
    for index in range(40):
        for item in build_twin("tenant-x", f"evt-{index}", ["A", "B"]).skus:
            assert item.stock_by_dc["DC-1"] <= item.daily_demand // 4
            assert 0 <= item.stock_by_dc["DC-2"] <= 600
            assert 10 <= item.orders_at_risk <= 150
            assert 1 <= item.units_per_order <= 3
            assert 36.0 <= item.delay_hours_before <= 120.0
            assert item.substitute_sku == f"{item.sku}-ALT"


@pytest.mark.parametrize("seed_event", [f"evt-{index}" for index in range(25)])
@pytest.mark.parametrize("action", ACTIONS)
def test_results_respect_bounds(seed_event, action):
    result = simulate(scope(event_id=seed_event), action)
    assert 0 <= result.orders_protected <= result.orders_at_risk
    assert result.orders_at_risk > 0
    assert result.estimated_cost >= 0
    assert result.expected_delay_hours_after <= result.expected_delay_hours_before
    assert result.synthetic is True
    assert result.action_type == action
    assert "not live" in result.assumptions[0]
    assert "Region 'west'" in result.assumptions[1]
    assert len(result.assumptions) == 2 + 2 * 3


def test_hold_for_review_protects_nothing_and_costs_nothing():
    result = simulate(scope(), "hold_for_review")
    assert result.orders_protected == 0
    assert result.estimated_cost == 0.0
    assert result.expected_delay_hours_after == result.expected_delay_hours_before
    assert any("held for review" in line for line in result.assumptions)


def test_reroute_uses_the_dc_with_most_spare_stock_and_is_capped_by_carrier(fixed_twin):
    # DC-3 spare 300 - 20 = 280, carrier 150 -> 75 orders of 2 units.
    fixed_twin(sku_twin())
    result = simulate(scope(), "reroute_inventory")
    assert (result.orders_at_risk, result.orders_protected) == (100, 75)
    assert result.estimated_cost == 75 * 2 * 2.0
    assert result.expected_delay_hours_before == 60.0
    assert result.expected_delay_hours_after == (75 * 20.0 + 25 * 60.0) / 100
    assert any("transfer from DC-3 (280 spare units)" in line for line in result.assumptions)


def test_reroute_is_limited_by_spare_stock(fixed_twin):
    fixed_twin(
        sku_twin(stock_by_dc={"DC-1": 0, "DC-2": 50, "DC-3": 30}, carrier_capacity_units=400)
    )
    result = simulate(scope(), "reroute_inventory")
    assert result.orders_protected == (50 - 20) // 2


def test_split_combines_affected_and_healthy_stock_within_capacity(fixed_twin):
    # DC-1 10 + min(80 + 280, 150) = 160 units -> 80 orders; surcharge per order.
    fixed_twin(sku_twin())
    result = simulate(scope(), "split_shipment")
    assert result.orders_protected == 80
    assert result.estimated_cost == 80 * 5.0
    assert result.expected_delay_hours_after == (80 * 30.0 + 20 * 60.0) / 100


def test_substitute_is_limited_by_substitute_stock(fixed_twin):
    fixed_twin(sku_twin())
    result = simulate(scope(), "substitute_sku")
    assert result.orders_protected == 25
    assert result.estimated_cost == 25 * 2 * 1.0
    assert any("SKU-1-ALT (50 units in stock)" in line for line in result.assumptions)


def test_protected_orders_never_arrive_later_than_before(fixed_twin):
    fixed_twin(sku_twin(transfer_lead_hours=90.0, orders_at_risk=10, carrier_capacity_units=400))
    result = simulate(scope(), "reroute_inventory")
    assert result.orders_protected == 10
    assert result.expected_delay_hours_after == 60.0


def test_aggregates_across_skus(fixed_twin):
    fixed_twin(sku_twin(), sku_twin(sku="SKU-2", orders_at_risk=50, delay_hours_before=30.0))
    result = simulate(scope(), "hold_for_review")
    assert result.orders_at_risk == 150
    assert result.expected_delay_hours_before == round((100 * 60.0 + 50 * 30.0) / 150, 2)


def test_result_contract_rejects_more_protected_than_at_risk():
    with pytest.raises(ValidationError, match="cannot exceed"):
        SimulationResult(
            action_type="split_shipment",
            orders_at_risk=1,
            orders_protected=2,
            expected_delay_hours_before=1,
            expected_delay_hours_after=1,
            estimated_cost=0,
        )


def endpoint_body(**overrides):
    body = scope().model_dump()
    body.update(overrides)
    return body


def test_simulation_endpoint_requires_service_token(monkeypatch):
    monkeypatch.setenv("SERVICE_TOKEN", "unit-token")
    client = TestClient(app)
    assert client.post("/internal/v1/simulations", json=endpoint_body()).status_code == 401
    wrong = {"X-Service-Token": "wrong"}
    assert (
        client.post("/internal/v1/simulations", headers=wrong, json=endpoint_body()).status_code
        == 401
    )


def test_simulation_endpoint_returns_the_deterministic_result(monkeypatch):
    monkeypatch.setenv("SERVICE_TOKEN", "unit-token")
    response = TestClient(app).post(
        "/internal/v1/simulations",
        headers=HEADERS,
        json=endpoint_body(action_type="substitute_sku"),
    )
    assert response.status_code == 200
    assert response.json() == simulate(scope(), "substitute_sku").model_dump()


@pytest.mark.parametrize(
    "overrides",
    [
        {"action_type": "execute_refund"},
        {"affected_skus": []},
        {"affected_skus": [""]},
        {"unexpected": "field"},
        {"tenant_id": ""},
    ],
)
def test_simulation_endpoint_validates_the_body(monkeypatch, overrides):
    monkeypatch.setenv("SERVICE_TOKEN", "unit-token")
    response = TestClient(app).post(
        "/internal/v1/simulations", headers=HEADERS, json=endpoint_body(**overrides)
    )
    assert response.status_code == 422


def test_analysis_recommendations_carry_simulations_without_extra_model_calls():
    model = ScriptedModel()
    result = run(model)
    option = result.recommendations[0]
    request = sample_request()
    assert option.simulation == simulate(request, option.action_type)
    assert option.simulation.synthetic is True
    assert result.model_calls == len(model.calls)
    assert simulate(scope(affected_skus=request.affected_skus), "reroute_inventory") == (
        option.simulation
    )
