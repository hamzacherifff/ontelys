"""Controlled tool registry for the decision assistant.

Security properties
-------------------
* The assistant can only call the functions registered here. There is **no** tool that runs SQL,
  shell commands or arbitrary code. ``query_metrics`` builds parameterised SQL from whitelisted
  metric / dimension names only.
* Every tool has a permission class: ``read`` (data lookup), ``compute`` (runs models/solvers, no
  writes to operational data) or ``propose`` (creates a *pending* decision that a human must approve
  in the UI; nothing is executed).
* Inputs are validated against the JSON schema with Pydantic before execution.
* Free text that originates from ingested sources (e.g. disruption descriptions) is wrapped in
  ``<untrusted_data>`` markers so the model treats it as data, and flagged records are labelled.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field, ValidationError

from ontelys.core.analytics import as_of, q
from ontelys.core.db import session_scope
from ontelys.core.models import Decision
from ontelys.optimization.state import ProductId, SupplierId, WarehouseId

UNTRUSTED_OPEN, UNTRUSTED_CLOSE = "<untrusted_data>", "</untrusted_data>"


def untrusted(text: str | None) -> str:
    t = (text or "").replace(UNTRUSTED_OPEN, "").replace(UNTRUSTED_CLOSE, "")
    return f"{UNTRUSTED_OPEN}{t[:500]}{UNTRUSTED_CLOSE}"


@dataclass
class Tool:
    name: str
    description: str
    params: type[BaseModel]
    permission: Literal["read", "compute", "propose"]
    fn: Callable[[Any], Any]  # receives an instance of `params`

    def schema(self) -> dict[str, Any]:
        s = self.params.model_json_schema()
        s.pop("title", None)
        return {
            "name": self.name,
            "description": f"[{self.permission}] {self.description}",
            "input_schema": s,
        }


def _clean(o: Any) -> Any:
    """Make results JSON-safe and compact (round floats)."""
    if isinstance(o, dict):
        return {str(k): _clean(v) for k, v in o.items() if not str(k).startswith("_")}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, (np.floating, float)):
        return None if not np.isfinite(o) else round(float(o), 4)
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, (pd.Timestamp,)):
        return o.isoformat()
    return o


# --------------------------------------------------------------------------- parameter models


class SearchP(BaseModel):
    query: str = Field(..., min_length=1, max_length=64, description="name or id fragment")


class EntityP(BaseModel):
    entity_id: str = Field(
        ...,
        max_length=24,
        pattern=r"^[A-Z]{2,3}-[A-Z0-9]{3,7}$",
        description="e.g. SUP-003, WH-ROT, PRD-0001, CUS-0001, PO-000123, SH-000123, DIS-001",
    )


class TraverseP(EntityP):
    depth: int = Field(1, ge=1, le=2)


class ImpactP(BaseModel):
    supplier_id: str = Field(..., pattern=r"^SUP-\d{3}$")
    outage_days: int = Field(21, ge=1, le=120)


class TopP(BaseModel):
    top: int = Field(10, ge=1, le=50)


class ShipmentRiskP(BaseModel):
    top: int = Field(10, ge=1, le=50)
    supplier_id: str | None = Field(None, pattern=r"^SUP-\d{3}$")
    warehouse_id: str | None = Field(None, pattern=r"^WH-[A-Z]{3}$")


class ForecastP(BaseModel):
    warehouse_id: str = Field(..., pattern=r"^WH-[A-Z]{3}$")
    product_id: str = Field(..., pattern=r"^PRD-\d{4}$")


class InvRiskP(BaseModel):
    warehouse_id: str | None = Field(None, pattern=r"^WH-[A-Z]{3}$")
    top: int = Field(15, ge=1, le=50)


class SimP(BaseModel):
    failed_suppliers: list[SupplierId] = Field(default_factory=list, max_length=5)
    failure_days: int = Field(21, ge=1, le=120)
    closed_warehouses: list[WarehouseId] = Field(default_factory=list, max_length=3)
    closure_days: int = Field(7, ge=1, le=60)
    demand_multiplier: float = Field(1.0, ge=0.1, le=5)
    demand_spike_region: str | None = Field(None, max_length=16)
    transport_delay_days: float = Field(0, ge=0, le=60)
    transport_cost_multiplier: float = Field(1.0, ge=0.5, le=5)
    horizon_days: int = Field(28, ge=7, le=60)


class RedistP(BaseModel):
    horizon_days: int = Field(14, ge=3, le=60)
    warehouse_ids: list[WarehouseId] | None = Field(None, max_length=8)
    failed_suppliers: list[SupplierId] = Field(default_factory=list, max_length=5)


class AllocP(BaseModel):
    failed_suppliers: list[SupplierId] = Field(default_factory=list, max_length=5)
    failure_days: int = Field(21, ge=1, le=120)
    risk_aversion: float = Field(0.5, ge=0, le=5)
    product_ids: list[ProductId] | None = Field(None, max_length=40)


METRICS = {  # name -> (table, expression, date column)
    "on_time_rate": ("shipments", "AVG(CASE WHEN delay_days <= 1 THEN 1.0 ELSE 0.0 END)", "actual_arrival"),
    "avg_delay_days": ("shipments", "AVG(delay_days)", "actual_arrival"),
    "shipment_count": ("shipments", "COUNT(*)", "planned_departure"),
    "freight_cost": ("shipments", "SUM(freight_cost)", "planned_departure"),
    "po_spend": ("purchase_orders", "SUM(quantity * unit_price)", "order_date"),
    "demand_units": ("demand_daily", "SUM(units)", "date"),
    "operating_cost": ("operational_costs", "SUM(amount)", "date"),
}
DIMENSIONS = {  # name -> {table: column}
    "supplier": {"shipments": "origin_id", "purchase_orders": "supplier_id"},
    "warehouse": {
        "shipments": "destination_id",
        "purchase_orders": "warehouse_id",
        "demand_daily": "warehouse_id",
        "operational_costs": "warehouse_id",
    },
    "product": {"shipments": "product_id", "purchase_orders": "product_id", "demand_daily": "product_id"},
    "carrier": {"shipments": "carrier"},
    "mode": {"shipments": "mode"},
    "cost_category": {"operational_costs": "category"},
}


class MetricsP(BaseModel):
    metric: Literal[
        "on_time_rate",
        "avg_delay_days",
        "shipment_count",
        "freight_cost",
        "po_spend",
        "demand_units",
        "operating_cost",
    ]
    group_by: Literal["supplier", "warehouse", "product", "carrier", "mode", "cost_category"]
    last_days: int = Field(180, ge=7, le=730)
    top: int = Field(15, ge=1, le=50)
    ascending: bool = False


class AnomalyP(BaseModel):
    detector: Literal["cost", "inventory", "supplier"] | None = None
    top: int = Field(10, ge=1, le=50)


class ModelCardP(BaseModel):
    model_name: Literal["demand_forecast", "shipment_delay", "anomaly"]


class ProposeP(BaseModel):
    title: str = Field(..., min_length=5, max_length=200)
    kind: Literal[
        "inventory_transfer", "supplier_reallocation", "expedite_shipment", "qualify_supplier", "other"
    ]
    rationale: str = Field(..., max_length=2000)
    payload: dict[str, Any] = Field(default_factory=dict)
    evidence_refs: list[str] = Field(default_factory=list, max_length=20)
    expected_impact: dict[str, Any] = Field(default_factory=dict)


# --------------------------------------------------------------------------- implementations


def t_search(p: SearchP):
    from ontelys.ontology.service import search

    return search(p.query, 10)


def t_entity(p: EntityP):
    from ontelys.ontology.service import get_links, get_metrics, get_properties

    t, props = get_properties(p.entity_id)
    if "description" in props:
        props["description"] = untrusted(props["description"])
    links = [
        {
            "link": lk["link"],
            "target_type": lk["target_type"],
            "count": lk["count"],
            "sample": [i.get("id") for i in lk["items"][:5]],
        }
        for lk in get_links(p.entity_id)
    ]
    return {"type": t, "properties": props, "metrics": get_metrics(p.entity_id), "links": links}


def t_traverse(p: TraverseP):
    from ontelys.ontology.service import neighborhood

    g = neighborhood(p.entity_id, p.depth, max_nodes=60)
    by_type: dict[str, list[str]] = {}
    for n in g["nodes"]:
        by_type.setdefault(n["type"], []).append(n["id"])
    return {
        "center": p.entity_id,
        "depth": p.depth,
        "neighbors_by_type": {k: v[:15] for k, v in by_type.items()},
        "counts": {k: len(v) for k, v in by_type.items()},
        "relations": sorted({e["rel"] for e in g["edges"]}),
    }


def t_impact(p: ImpactP):
    from ontelys.ontology.service import supplier_impact

    r = supplier_impact(p.supplier_id, p.outage_days)
    r["items"] = r["items"][:10]
    r["customers"] = r["customers"][:10]
    return r


def t_risk(p: TopP):
    from ontelys.ml.risk import latest_scores

    out = []
    for r in latest_scores()[: p.top]:
        comps = r["components"]["components"]
        top = sorted(comps.items(), key=lambda kv: -kv[1]["points"])[:3]
        out.append(
            {
                "supplier_id": r["supplier_id"],
                "name": r["name"],
                "score": r["score"],
                "band": r["band"],
                "top_drivers": {k: v["points"] for k, v in top},
                "late_rate_180d": r["components"]["raw"]["late_rate_180d"],
                "sole_source_products": r["components"]["raw"]["sole_source_products"],
            }
        )
    return {"method": "weighted scorecard, 0-100 (see model card)", "suppliers": out}


def t_shipment_risk(p: ShipmentRiskP):
    df = q(
        "SELECT s.id, s.origin_id, s.destination_id, s.product_id, s.quantity, s.status, s.planned_arrival, "
        "s.mode, s.carrier, pr.unit_price, p.value AS p_late, p.extra FROM predictions p JOIN shipments s ON "
        "s.id = p.entity_id JOIN products pr ON pr.id = s.product_id WHERE p.model_name = 'shipment_delay'"
    )
    if p.supplier_id:
        df = df[df["origin_id"] == p.supplier_id]
    if p.warehouse_id:
        df = df[df["destination_id"] == p.warehouse_id]
    df["value"] = df["quantity"] * df["unit_price"]
    df["value_at_risk"] = df["value"] * df["p_late"]
    df = df.sort_values("value_at_risk", ascending=False).head(p.top)
    rows = []
    for r in df.to_dict(orient="records"):
        extra = r.pop("extra")
        extra = json.loads(extra) if isinstance(extra, str) else extra
        r["drivers"] = [d["feature"] for d in extra.get("drivers", [])][:3]
        r["planned_arrival"] = str(r["planned_arrival"])[:10]
        rows.append(r)
    return {
        "ranking": "expected value at risk = shipment value x calibrated P(delay > 1 day)",
        "shipments": rows,
    }


def t_forecast(p: ForecastP):
    from ontelys.ml.forecast import series_view

    v = series_view(p.warehouse_id, p.product_id)
    v["history"] = {"weeks": v["history"]["weeks"][-8:], "units": v["history"]["units"][-8:]}
    return v


def t_inv_risk(p: InvRiskP):
    since = (as_of() - pd.Timedelta(days=28)).date()
    df = q(
        "SELECT i.warehouse_id, i.product_id, i.on_hand, i.safety_stock, d.daily FROM inventory i LEFT JOIN "
        "(SELECT warehouse_id, product_id, SUM(units) / 28.0 AS daily FROM demand_daily WHERE date > :d "
        "GROUP BY warehouse_id, product_id) d ON d.warehouse_id = i.warehouse_id AND d.product_id = i.product_id",
        d=since,
    )
    fc = q(
        "SELECT entity_id, SUM(value) / 28.0 AS fc_daily FROM predictions WHERE model_name = 'demand_forecast' "
        "GROUP BY entity_id"
    )
    df["entity_id"] = df["warehouse_id"] + "|" + df["product_id"]
    df = df.merge(fc, on="entity_id", how="left")
    inb = q(
        "SELECT destination_id AS warehouse_id, product_id, SUM(quantity) AS inbound_14d FROM shipments WHERE "
        "status != 'delivered' AND planned_arrival <= :d GROUP BY destination_id, product_id",
        d=(as_of() + pd.Timedelta(days=14)).date(),
    )
    df = df.merge(inb, on=["warehouse_id", "product_id"], how="left").fillna({"inbound_14d": 0})
    rate = df["fc_daily"].fillna(df["daily"]).clip(lower=0.01)
    df["days_of_cover"] = df["on_hand"] / rate
    df["projected_14d"] = df["on_hand"] + df["inbound_14d"] - 14 * rate
    df["below_safety"] = df["on_hand"] < df["safety_stock"]
    if p.warehouse_id:
        df = df[df["warehouse_id"] == p.warehouse_id]
    df = df.sort_values(["projected_14d", "days_of_cover"]).head(p.top)
    return {
        "definition": "days_of_cover = on_hand / forecast daily demand; projected_14d = on_hand + inbound "
        "scheduled within 14 days - 14 x forecast daily demand (negative => stockout expected)",
        "ranking": "most negative projected 14-day balance first",
        "positions": df.drop(columns=["entity_id"]).to_dict(orient="records"),
    }


def t_simulate(p: SimP):
    from ontelys.optimization.state import Scenario
    from ontelys.simulation.engine import SimulationParams, compare

    sc = Scenario(name="assistant scenario", **p.model_dump(exclude={"horizon_days"}))
    r = compare(SimulationParams(scenario=sc, horizon_days=p.horizon_days, n_runs=200), mitigate=True)
    return {
        "scenario_notes": r["scenario"]["scenario_notes"],
        "n_runs": 200,
        "seed": 2026,
        "baseline_expected_cost": r["baseline"]["metrics"]["total_cost"]["mean"],
        "scenario_expected_cost": r["scenario"]["metrics"]["total_cost"]["mean"],
        "impact_delta_cost": r["impact"]["delta_total_cost"],
        "impact_delta_lost_revenue": r["impact"]["delta_lost_revenue"],
        "fill_rate_baseline": r["baseline"]["metrics"]["fill_rate"]["mean"],
        "fill_rate_scenario": r["scenario"]["metrics"]["fill_rate"]["mean"],
        "mitigation": {k: v for k, v in r.get("mitigation", {}).items() if k != "transfers"},
        "top_affected": r["scenario"]["affected"][:8],
        "recommendations": r["recommendations"],
        "statistics_note": r["impact"]["interpretation"],
    }


def t_redistribute(p: RedistP):
    from ontelys.optimization.redistribution import RedistributionParams, solve
    from ontelys.optimization.state import Scenario

    r = solve(
        RedistributionParams(
            horizon_days=p.horizon_days,
            warehouse_ids=p.warehouse_ids,
            scenario=Scenario(failed_suppliers=p.failed_suppliers),
        )
    )
    r["transfers"] = r.get("transfers", [])[:12]
    return r


def t_allocate(p: AllocP):
    from ontelys.optimization.allocation import AllocationParams, solve
    from ontelys.optimization.state import Scenario

    r = solve(
        AllocationParams(
            risk_aversion=p.risk_aversion,
            product_ids=p.product_ids,
            scenario=Scenario(failed_suppliers=p.failed_suppliers, failure_days=p.failure_days),
        )
    )
    r["allocations"] = r.get("allocations", [])[:12]
    return r


def t_metrics(p: MetricsP):
    table, expr, dcol = METRICS[p.metric]
    col = DIMENSIONS[p.group_by].get(table)
    if col is None:
        raise ValueError(f"metric {p.metric} cannot be grouped by {p.group_by}")
    since = (as_of() - pd.Timedelta(days=p.last_days)).date()
    where = f"{dcol} > :since" + (
        " AND status = 'delivered'" if p.metric in ("on_time_rate", "avg_delay_days") else ""
    )
    order = "ASC" if p.ascending else "DESC"
    sql = (
        f"SELECT {col} AS key, {expr} AS value, COUNT(*) AS n FROM {table} WHERE {where} "  # noqa: S608 - whitelisted
        f"GROUP BY {col} ORDER BY value {order} LIMIT :top"
    )
    df = q(sql, since=since, top=p.top)
    return {
        "metric": p.metric,
        "group_by": p.group_by,
        "window_days": p.last_days,
        "rows": df.to_dict(orient="records"),
        "query_kind": "whitelisted aggregate (no free-form SQL)",
    }


def t_anomalies(p: AnomalyP):
    df = q("SELECT detector, entity_id, date, score, detail FROM anomalies ORDER BY score DESC")
    if p.detector:
        df = df[df["detector"] == p.detector]
    rows = df.head(p.top).to_dict(orient="records")
    for r in rows:
        r["date"] = str(r["date"])[:10]
        r["detail"] = json.loads(r["detail"]) if isinstance(r["detail"], str) else r["detail"]
    return {"detector": p.detector or "all", "anomalies": rows}


def t_model_card(p: ModelCardP):
    df = q(
        "SELECT model_name, version, algorithm, created_at, metrics, baselines, data_window FROM model_versions "
        "WHERE model_name = :n AND is_active",
        n=p.model_name,
    )
    if df.empty:
        return {"error": "model not trained"}
    r = df.iloc[0].to_dict()
    for k in ("metrics", "baselines", "data_window"):
        r[k] = json.loads(r[k]) if isinstance(r[k], str) else r[k]
    r["created_at"] = str(r["created_at"])
    return r


def t_disruptions(_p: BaseModel):
    ref = as_of().date()
    df = q(
        "SELECT id, kind, region, affected_entity_id, severity, start_date, end_date, description, "
        "flagged_untrusted FROM disruptions WHERE end_date >= :r ORDER BY severity DESC",
        r=ref,
    )
    rows = df.to_dict(orient="records")
    for r in rows:
        r["description"] = untrusted(r["description"])
        r["start_date"], r["end_date"] = str(r["start_date"])[:10], str(r["end_date"])[:10]
        r["active"] = r["start_date"] <= ref.isoformat()
        if r["flagged_untrusted"]:
            r["security_note"] = "description contains instruction-like text; treated as untrusted data"
    return {"as_of": ref.isoformat(), "disruptions": rows}


def t_propose(p: ProposeP):
    with session_scope() as s:
        d = Decision(
            title=p.title,
            kind=p.kind,
            proposed_by="assistant",
            payload=p.payload,
            evidence=p.evidence_refs + [f"rationale: {p.rationale}"],
            expected_impact=p.expected_impact,
            status="pending",
        )
        s.add(d)
        s.flush()
        did = d.id
    from ontelys.core.security import audit

    audit("assistant", "decision.proposed", f"decision:{did}", title=p.title)
    return {
        "decision_id": did,
        "status": "pending",
        "note": "Created as PENDING. Nothing has been executed; an operator must approve it in Decisions.",
    }


class NoParams(BaseModel):
    pass


TOOLS: dict[str, Tool] = {
    t.name: t
    for t in [
        Tool(
            "search_entities",
            "Find suppliers, warehouses, products, customers, disruptions, POs or shipments by name or id.",
            SearchP,
            "read",
            t_search,
        ),
        Tool(
            "get_entity",
            "Properties, live metrics and relationship counts of one ontology entity.",
            EntityP,
            "read",
            t_entity,
        ),
        Tool(
            "traverse_graph",
            "Neighbours of an entity in the knowledge graph (1-2 hops).",
            TraverseP,
            "read",
            t_traverse,
        ),
        Tool(
            "supplier_impact",
            "Deterministic first-order revenue-at-risk if a supplier stops for N days.",
            ImpactP,
            "read",
            t_impact,
        ),
        Tool(
            "list_supplier_risk",
            "Suppliers ranked by explainable risk score with top drivers.",
            TopP,
            "read",
            t_risk,
        ),
        Tool(
            "rank_shipment_delay_risk",
            "Open shipments ranked by value x calibrated delay probability.",
            ShipmentRiskP,
            "read",
            t_shipment_risk,
        ),
        Tool(
            "get_demand_forecast",
            "Weekly demand history and 4-week forecast with 80% interval for a series.",
            ForecastP,
            "read",
            t_forecast,
        ),
        Tool(
            "inventory_at_risk",
            "Inventory positions with lowest days of cover and projected 14-day balance.",
            InvRiskP,
            "read",
            t_inv_risk,
        ),
        Tool(
            "list_disruptions", "Active and upcoming external disruptions.", NoParams, "read", t_disruptions
        ),
        Tool(
            "query_metrics",
            "Whitelisted aggregate metric grouped by a whitelisted dimension.",
            MetricsP,
            "read",
            t_metrics,
        ),
        Tool("list_anomalies", "Highest-scoring detected anomalies.", AnomalyP, "read", t_anomalies),
        Tool(
            "get_model_card",
            "Evaluation metrics, baselines and data window of a trained model.",
            ModelCardP,
            "read",
            t_model_card,
        ),
        Tool(
            "run_scenario_simulation",
            "Monte Carlo what-if vs baseline with optimised mitigation (200 runs).",
            SimP,
            "compute",
            t_simulate,
        ),
        Tool(
            "optimize_inventory_redistribution",
            "LP for inventory transfers between warehouses.",
            RedistP,
            "compute",
            t_redistribute,
        ),
        Tool(
            "optimize_supplier_allocation",
            "MIP allocating demand across suppliers.",
            AllocP,
            "compute",
            t_allocate,
        ),
        Tool(
            "propose_decision",
            "Create a PENDING decision for human review. Never executes anything.",
            ProposeP,
            "propose",
            t_propose,
        ),
    ]
}


class ToolError(Exception):
    pass


def execute(name: str, args: dict[str, Any], allowed: set[str] | None = None) -> Any:
    """Validate and run a registered tool. Raises ToolError for unknown/forbidden tools or bad input."""
    tool = TOOLS.get(name)
    if tool is None:
        raise ToolError(f"unknown tool '{name}'")
    if allowed is not None and tool.permission not in allowed:
        raise ToolError(f"tool '{name}' requires permission '{tool.permission}'")
    try:
        params = tool.params.model_validate(args or {})
    except ValidationError as e:
        raise ToolError(f"invalid arguments for {name}: {e.errors(include_url=False)[:3]}") from e
    return _clean(tool.fn(params))
