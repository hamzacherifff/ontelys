"""Planning state shared by the optimisers and the simulator: one consistent snapshot of the world.

Scenario modifiers (supplier failures, closures, demand spikes, cost changes) are applied here so
that optimisation and simulation always reason about exactly the same assumptions.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Annotated, Any

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field, StringConstraints

from ontelys.core.analytics import as_of, q
from ontelys.ml.forecast import daily_forecast_matrix

SupplierId = Annotated[str, StringConstraints(pattern=r"^SUP-\d{3}$")]
WarehouseId = Annotated[str, StringConstraints(pattern=r"^WH-[A-Z]{3}$")]
ProductId = Annotated[str, StringConstraints(pattern=r"^PRD-\d{4}$")]


class Scenario(BaseModel):
    """What-if modifiers. All fields optional; an empty scenario is the baseline."""

    name: str = Field("baseline", max_length=80)
    failed_suppliers: list[SupplierId] = Field(default_factory=list, max_length=10)
    failure_days: int = Field(21, ge=1, le=120)
    closed_warehouses: list[WarehouseId] = Field(default_factory=list, max_length=5)
    closure_days: int = Field(7, ge=1, le=60)
    demand_multiplier: float = Field(1.0, ge=0.1, le=5.0)
    demand_spike_region: str | None = Field(
        None, max_length=16
    )  # restrict multiplier to a region (None = all)
    demand_spike_category: str | None = Field(None, max_length=32)
    transport_delay_days: float = Field(0.0, ge=0, le=60)  # extra delay on all inbound/in-flight shipments
    transport_cost_multiplier: float = Field(1.0, ge=0.5, le=5.0)
    inventory_loss_pct: float = Field(0.0, ge=0, le=1.0)
    inventory_loss_warehouses: list[WarehouseId] = Field(default_factory=list, max_length=8)

    def fingerprint(self) -> str:
        return hashlib.sha256(json.dumps(self.model_dump(), sort_keys=True).encode()).hexdigest()[:16]


@dataclass
class PlanningState:
    as_of: pd.Timestamp
    warehouses: pd.DataFrame
    products: pd.DataFrame
    suppliers: pd.DataFrame
    w_ids: list[str]
    p_ids: list[str]
    on_hand: np.ndarray  # (W, P)
    safety: np.ndarray
    reorder_point: np.ndarray
    daily_mu: np.ndarray  # expected daily demand (W, P) after scenario
    daily_sd: np.ndarray
    capacity: np.ndarray  # (W,)
    holding: np.ndarray  # (W,)
    price: np.ndarray  # (P,)
    unit_cost: np.ndarray
    weight: np.ndarray
    lane_cost: np.ndarray  # (W, W) per kg, transport multiplier applied
    lane_days: np.ndarray  # (W, W)
    inbound: pd.DataFrame  # open shipments with predicted delay probability
    sourcing: pd.DataFrame  # supplier_products + lane cost/days to each warehouse + late rate
    scenario: Scenario
    notes: list[str] = field(default_factory=list)

    def idx_w(self, w: str) -> int:
        return self.w_ids.index(w)


def load_state(scenario: Scenario | None = None) -> PlanningState:
    sc = scenario or Scenario()
    ref = as_of()
    wh = q("SELECT id, name, region, capacity_units, holding_cost_per_unit_day FROM warehouses ORDER BY id")
    pr = q("SELECT id, name, category, unit_cost, unit_price, weight_kg FROM products ORDER BY id")
    su = q("SELECT id, name, region, capacity_units_per_week FROM suppliers ORDER BY id")
    w_ids, p_ids = wh["id"].tolist(), pr["id"].tolist()
    W, P = len(w_ids), len(p_ids)
    wi = {w: i for i, w in enumerate(w_ids)}
    pj = {p: j for j, p in enumerate(p_ids)}

    inv = q("SELECT warehouse_id, product_id, on_hand, safety_stock, reorder_point FROM inventory")
    on_hand, safety, rop = np.zeros((W, P)), np.zeros((W, P)), np.zeros((W, P))
    for r in inv.itertuples(index=False):
        on_hand[wi[r.warehouse_id], pj[r.product_id]] = r.on_hand
        safety[wi[r.warehouse_id], pj[r.product_id]] = r.safety_stock
        rop[wi[r.warehouse_id], pj[r.product_id]] = r.reorder_point
    notes = []
    if sc.inventory_loss_pct > 0:
        targets = sc.inventory_loss_warehouses or w_ids
        for w in targets:
            if w in wi:
                on_hand[wi[w]] *= 1 - sc.inventory_loss_pct
        notes.append(f"inventory reduced by {sc.inventory_loss_pct:.0%} at {', '.join(targets)}")

    fc = daily_forecast_matrix()
    mu, sd = np.zeros((W, P)), np.zeros((W, P))
    for r in fc.itertuples(index=False):
        if r.warehouse_id in wi and r.product_id in pj:
            mu[wi[r.warehouse_id], pj[r.product_id]] = r.daily
            sd[wi[r.warehouse_id], pj[r.product_id]] = r.daily_sd
    if sc.demand_multiplier != 1.0:
        wmask = np.array([sc.demand_spike_region in (None, reg) for reg in wh["region"]])
        pmask = np.array([sc.demand_spike_category in (None, c) for c in pr["category"]])
        m = np.outer(wmask, pmask)
        mu = np.where(m, mu * sc.demand_multiplier, mu)
        sd = np.where(m, sd * sc.demand_multiplier, sd)
        notes.append(
            f"demand x{sc.demand_multiplier} ({sc.demand_spike_region or 'all regions'}, "
            f"{sc.demand_spike_category or 'all categories'})"
        )

    routes = q("SELECT origin_id, destination_id, cost_per_unit, transit_days, mode FROM routes")
    lane_cost, lane_days = np.full((W, W), np.inf), np.full((W, W), np.inf)
    for r in routes[routes["origin_id"].isin(w_ids) & routes["destination_id"].isin(w_ids)].itertuples(
        index=False
    ):
        lane_cost[wi[r.origin_id], wi[r.destination_id]] = r.cost_per_unit * sc.transport_cost_multiplier
        lane_days[wi[r.origin_id], wi[r.destination_id]] = r.transit_days

    inbound = q(
        "SELECT s.id, s.origin_id, s.destination_id, s.product_id, s.quantity, s.planned_arrival, s.status, "
        "s.mode, p.value AS p_late FROM shipments s LEFT JOIN predictions p ON p.entity_id = s.id AND "
        "p.model_name = 'shipment_delay' WHERE s.status != 'delivered'"
    )
    inbound["planned_arrival"] = pd.to_datetime(inbound["planned_arrival"])
    inbound["day"] = (inbound["planned_arrival"] - ref).dt.days.clip(lower=0) + sc.transport_delay_days
    inbound["p_late"] = inbound["p_late"].fillna(0.3)
    inbound["cancelled"] = inbound["origin_id"].isin(sc.failed_suppliers) & (inbound["status"] == "planned")
    if sc.failed_suppliers:
        notes.append(
            f"suppliers {', '.join(sc.failed_suppliers)} unavailable for {sc.failure_days} days "
            f"({int(inbound['cancelled'].sum())} planned shipments cancelled)"
        )
    if sc.transport_delay_days:
        notes.append(f"+{sc.transport_delay_days:g} days on all inbound shipments")
    if sc.closed_warehouses:
        notes.append(f"warehouses {', '.join(sc.closed_warehouses)} closed for {sc.closure_days} days")

    sp = q(
        "SELECT sp.supplier_id, sp.product_id, sp.unit_price, sp.min_order_qty, sp.is_primary FROM supplier_products sp"
    )
    lanes = routes.rename(columns={"origin_id": "supplier_id", "destination_id": "warehouse_id"})
    sourcing = sp.merge(lanes, on="supplier_id")
    sourcing = sourcing[sourcing["warehouse_id"].isin(w_ids)].copy()
    sourcing["cost_per_unit"] *= sc.transport_cost_multiplier
    late = q("SELECT supplier_id, components FROM supplier_risk_scores")
    rates = {}
    for r in late.itertuples(index=False):
        c = r.components if isinstance(r.components, dict) else json.loads(r.components)
        rates[r.supplier_id] = c["raw"]["late_rate_180d"]
    sourcing["late_rate"] = sourcing["supplier_id"].map(rates).fillna(0.3)
    sourcing["available"] = ~sourcing["supplier_id"].isin(sc.failed_suppliers)

    return PlanningState(
        as_of=ref,
        warehouses=wh,
        products=pr,
        suppliers=su,
        w_ids=w_ids,
        p_ids=p_ids,
        on_hand=on_hand,
        safety=safety,
        reorder_point=rop,
        daily_mu=mu,
        daily_sd=sd,
        capacity=wh["capacity_units"].to_numpy(float),
        holding=wh["holding_cost_per_unit_day"].to_numpy(float),
        price=pr["unit_price"].to_numpy(float),
        unit_cost=pr["unit_cost"].to_numpy(float),
        weight=pr["weight_kg"].to_numpy(float),
        lane_cost=lane_cost,
        lane_days=lane_days,
        inbound=inbound,
        sourcing=sourcing,
        scenario=sc,
        notes=notes,
    )


def params_hash(kind: str, params: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps({"kind": kind, **params}, sort_keys=True, default=str).encode()
    ).hexdigest()
