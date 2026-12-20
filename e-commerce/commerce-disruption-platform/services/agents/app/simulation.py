# Author: Animesh Kumar Dubey
"""Deterministic what-if simulation of recovery actions against a synthetic digital twin.

The twin is not live data. It is generated from ``sha256(tenant_id:event_id)``, so the same
tenant, event and SKUs always produce the same stock, demand, capacity and cost figures, and
therefore the same simulation result. Nothing here calls a model or changes any system.
"""

from __future__ import annotations

import hashlib
import random
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from app.domain import RecoveryAction, SimulationResult

AFFECTED_DC = "DC-1"
HEALTHY_DCS = ("DC-2", "DC-3")
DISTRIBUTION_CENTRES = (AFFECTED_DC, *HEALTHY_DCS)


class TwinScope(Protocol):
    """The request fields the simulator needs; satisfied by DisruptionRequest and
    SimulationRequest alike, so an analysis and the simulation endpoint agree."""

    tenant_id: str
    event_id: str
    affected_skus: list[str]
    region: str


@dataclass(frozen=True)
class SkuTwin:
    """Synthetic state of one affected SKU across the three distribution centres."""

    sku: str
    stock_by_dc: dict[str, int]
    daily_demand: int
    units_per_order: int
    orders_at_risk: int
    carrier_capacity_units: int
    transfer_cost_per_unit: float
    transfer_lead_hours: float
    split_surcharge_per_order: float
    direct_ship_lead_hours: float
    substitute_sku: str
    substitute_stock: int
    substitution_cost_per_unit: float
    substitute_lead_hours: float
    delay_hours_before: float

    def spare_units(self, dc: str) -> int:
        """Stock a healthy DC can release after keeping half a day of its own demand."""
        return max(0, self.stock_by_dc[dc] - self.daily_demand // 2)


@dataclass(frozen=True)
class DigitalTwin:
    seed_hex: str
    skus: tuple[SkuTwin, ...]


def _seed(material: str) -> int:
    return int.from_bytes(hashlib.sha256(material.encode()).digest()[:8], "big")


def build_twin(tenant_id: str, event_id: str, skus: Sequence[str]) -> DigitalTwin:
    """Generate the synthetic twin; each SKU gets its own stream so SKU order never matters."""
    seed_hex = hashlib.sha256(f"{tenant_id}:{event_id}".encode()).hexdigest()
    base_delay = random.Random(_seed(seed_hex)).uniform(36.0, 96.0)
    twins: list[SkuTwin] = []
    for sku in dict.fromkeys(skus):
        rng = random.Random(_seed(f"{seed_hex}:{sku}"))
        daily_demand = rng.randint(20, 200)
        stock = {
            AFFECTED_DC: rng.randint(0, daily_demand // 4),
            HEALTHY_DCS[0]: rng.randint(0, 600),
            HEALTHY_DCS[1]: rng.randint(0, 600),
        }
        twins.append(
            SkuTwin(
                sku=sku,
                stock_by_dc=stock,
                daily_demand=daily_demand,
                units_per_order=rng.randint(1, 3),
                orders_at_risk=rng.randint(10, 150),
                carrier_capacity_units=rng.randint(50, 400),
                transfer_cost_per_unit=round(rng.uniform(1.5, 6.0), 2),
                transfer_lead_hours=round(rng.uniform(12.0, 30.0), 1),
                split_surcharge_per_order=round(rng.uniform(3.0, 9.0), 2),
                direct_ship_lead_hours=round(rng.uniform(18.0, 34.0), 1),
                substitute_sku=f"{sku}-ALT",
                substitute_stock=rng.randint(0, 300),
                substitution_cost_per_unit=round(rng.uniform(0.5, 3.0), 2),
                substitute_lead_hours=round(rng.uniform(6.0, 12.0), 1),
                delay_hours_before=round(base_delay + rng.uniform(0.0, 24.0), 1),
            )
        )
    return DigitalTwin(seed_hex=seed_hex, skus=tuple(twins))


def _reroute(twin: SkuTwin) -> tuple[int, float, float, str]:
    source = max(HEALTHY_DCS, key=twin.spare_units)
    spare = twin.spare_units(source)
    movable = min(spare, twin.carrier_capacity_units)
    protected = min(twin.orders_at_risk, movable // twin.units_per_order)
    cost = protected * twin.units_per_order * twin.transfer_cost_per_unit
    note = (
        f"{twin.sku}: transfer from {source} ({spare} spare units) to {AFFECTED_DC}, limited by "
        f"carrier capacity of {twin.carrier_capacity_units} units/day at "
        f"{twin.transfer_cost_per_unit:.2f} per unit, {twin.transfer_lead_hours:.1f}h lead time."
    )
    return protected, cost, twin.transfer_lead_hours, note


def _split(twin: SkuTwin) -> tuple[int, float, float, str]:
    spare = sum(twin.spare_units(dc) for dc in HEALTHY_DCS)
    available = twin.stock_by_dc[AFFECTED_DC] + min(spare, twin.carrier_capacity_units)
    protected = min(twin.orders_at_risk, available // twin.units_per_order)
    cost = protected * twin.split_surcharge_per_order
    note = (
        f"{twin.sku}: ship {twin.stock_by_dc[AFFECTED_DC]} units from {AFFECTED_DC} and up to "
        f"{spare} spare units from {' and '.join(HEALTHY_DCS)} as separate parcels, limited by "
        f"carrier capacity of {twin.carrier_capacity_units} units/day; surcharge "
        f"{twin.split_surcharge_per_order:.2f} per order, {twin.direct_ship_lead_hours:.1f}h lead."
    )
    return protected, cost, twin.direct_ship_lead_hours, note


def _substitute(twin: SkuTwin) -> tuple[int, float, float, str]:
    protected = min(twin.orders_at_risk, twin.substitute_stock // twin.units_per_order)
    cost = protected * twin.units_per_order * twin.substitution_cost_per_unit
    note = (
        f"{twin.sku}: offer {twin.substitute_sku} ({twin.substitute_stock} units in stock) at a "
        f"cost of {twin.substitution_cost_per_unit:.2f} per unit, "
        f"{twin.substitute_lead_hours:.1f}h lead time."
    )
    return protected, cost, twin.substitute_lead_hours, note


def _hold(twin: SkuTwin) -> tuple[int, float, float, str]:
    note = f"{twin.sku}: no orders move while held for review; delay is unchanged."
    return 0, 0.0, twin.delay_hours_before, note


_ACTIONS = {
    "reroute_inventory": _reroute,
    "split_shipment": _split,
    "substitute_sku": _substitute,
    "hold_for_review": _hold,
}


def simulate(request: TwinScope, action_type: RecoveryAction) -> SimulationResult:
    """Estimate how one recovery action would change orders at risk, delay and cost."""
    twin = build_twin(request.tenant_id, request.event_id, request.affected_skus)
    action = _ACTIONS[action_type]
    assumptions = [
        "Synthetic digital twin generated from the tenant and event identifiers; "
        "these are not live inventory, order or carrier figures.",
        f"Region '{request.region}': {len(twin.skus)} SKU(s) across {AFFECTED_DC} (affected), "
        f"{HEALTHY_DCS[0]} and {HEALTHY_DCS[1]}; each healthy centre keeps half a day of its own "
        "demand.",
    ]
    at_risk = protected_total = 0
    cost_total = delay_before_total = delay_after_total = 0.0
    for sku in twin.skus:
        protected, cost, lead_hours, note = action(sku)
        unprotected = sku.orders_at_risk - protected
        at_risk += sku.orders_at_risk
        protected_total += protected
        cost_total += cost
        delay_before_total += sku.orders_at_risk * sku.delay_hours_before
        delay_after_total += (
            protected * min(lead_hours, sku.delay_hours_before)
            + unprotected * sku.delay_hours_before
        )
        stock = ", ".join(f"{dc}={sku.stock_by_dc[dc]}" for dc in DISTRIBUTION_CENTRES)
        assumptions.append(
            f"{sku.sku}: stock {stock}; daily demand {sku.daily_demand} units; "
            f"{sku.units_per_order} unit(s) per order; {sku.orders_at_risk} open orders at risk; "
            f"current expected delay {sku.delay_hours_before:.1f}h."
        )
        assumptions.append(note)
    return SimulationResult(
        action_type=action_type,
        orders_at_risk=at_risk,
        orders_protected=protected_total,
        expected_delay_hours_before=round(delay_before_total / at_risk, 2),
        expected_delay_hours_after=round(delay_after_total / at_risk, 2),
        estimated_cost=round(cost_total, 2),
        assumptions=assumptions,
    )
