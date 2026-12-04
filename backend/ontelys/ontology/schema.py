"""The ontology: typed operational objects, their properties, links, metrics and actions.

This is a *semantic layer* over the canonical tables. The registry below is the single source of
truth used by the API, the graph builder, the entity explorer and the assistant's tools.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class LinkType:
    name: str
    target: str
    description: str


@dataclass(frozen=True)
class ActionType:
    name: str
    label: str
    description: str
    kind: str  # "analysis" (read-only, runs immediately) | "decision" (requires human approval)


@dataclass(frozen=True)
class ObjectType:
    name: str
    table: str
    id_prefix: str
    title_field: str
    description: str
    properties: tuple[str, ...]
    links: tuple[LinkType, ...] = ()
    actions: tuple[ActionType, ...] = ()
    metrics: tuple[str, ...] = field(default_factory=tuple)


SIM_FAIL = ActionType(
    "simulate_supplier_failure",
    "Simulate failure",
    "Monte Carlo simulation of this supplier becoming unavailable",
    "analysis",
)
ALT_SOURCE = ActionType(
    "optimize_allocation",
    "Re-allocate sourcing",
    "Optimise supplier allocation for the products this supplier provides",
    "analysis",
)
REBALANCE = ActionType(
    "optimize_redistribution",
    "Rebalance inventory",
    "Optimise inventory transfers into/out of this warehouse",
    "analysis",
)
SIM_CLOSE = ActionType(
    "simulate_warehouse_closure",
    "Simulate closure",
    "Simulate this warehouse closing temporarily",
    "analysis",
)
EXPEDITE = ActionType(
    "propose_expedite", "Propose expedite", "Propose expediting this shipment (requires approval)", "decision"
)
FORECAST = ActionType("forecast_demand", "Forecast demand", "Demand forecast for this product", "analysis")

OBJECT_TYPES: dict[str, ObjectType] = {
    t.name: t
    for t in [
        ObjectType(
            "Supplier",
            "suppliers",
            "SUP-",
            "name",
            "A vendor that manufactures and ships products.",
            (
                "name",
                "country",
                "region",
                "tier",
                "capacity_units_per_week",
                "nominal_lead_time_days",
                "status",
                "lat",
                "lon",
            ),
            (
                LinkType("supplies", "Product", "Products this supplier can provide"),
                LinkType("fulfills", "PurchaseOrder", "Purchase orders placed with this supplier"),
                LinkType("ships_to", "Warehouse", "Warehouses that receive goods from this supplier"),
                LinkType("affected_by", "Disruption", "Disruptions affecting this supplier or its region"),
            ),
            (SIM_FAIL, ALT_SOURCE),
            ("on_time_rate", "avg_delay_days", "spend_90d", "open_po_value", "risk_score"),
        ),
        ObjectType(
            "Warehouse",
            "warehouses",
            "WH-",
            "name",
            "A distribution center holding inventory.",
            ("name", "city", "region", "capacity_units", "holding_cost_per_unit_day", "status", "lat", "lon"),
            (
                LinkType("stocks", "Product", "Products held in inventory"),
                LinkType("receives", "Shipment", "Inbound shipments"),
                LinkType("serves", "Customer", "Customers served from this site"),
                LinkType("sourced_from", "Supplier", "Suppliers shipping to this site"),
            ),
            (REBALANCE, SIM_CLOSE),
            ("units_on_hand", "utilization", "skus_below_safety", "inbound_units", "cost_30d"),
        ),
        ObjectType(
            "Product",
            "products",
            "PRD-",
            "name",
            "A stock-keeping unit.",
            ("name", "category", "unit_cost", "unit_price", "weight_kg"),
            (
                LinkType("supplied_by", "Supplier", "Suppliers able to provide this product"),
                LinkType("stocked_at", "Warehouse", "Warehouses holding this product"),
                LinkType("ordered_by", "Customer", "Customers who ordered it in the last 12 weeks"),
            ),
            (FORECAST,),
            ("demand_28d", "units_on_hand", "days_of_cover", "n_suppliers"),
        ),
        ObjectType(
            "Customer",
            "customers",
            "CUS-",
            "name",
            "A buyer served by a home warehouse.",
            ("name", "segment", "region", "service_level_target", "home_warehouse_id"),
            (
                LinkType("served_by", "Warehouse", "Home warehouse"),
                LinkType("orders", "Product", "Products ordered in the last 12 weeks"),
            ),
            (),
            ("revenue_12w", "orders_12w"),
        ),
        ObjectType(
            "PurchaseOrder",
            "purchase_orders",
            "PO-",
            "id",
            "An order placed with a supplier.",
            (
                "supplier_id",
                "warehouse_id",
                "product_id",
                "quantity",
                "unit_price",
                "order_date",
                "promised_date",
                "status",
            ),
            (
                LinkType("placed_with", "Supplier", "Supplier"),
                LinkType("ships_as", "Shipment", "Shipment"),
                LinkType("for_product", "Product", "Product"),
                LinkType("to_warehouse", "Warehouse", "Destination"),
            ),
            (),
            ("value",),
        ),
        ObjectType(
            "Shipment",
            "shipments",
            "SH-",
            "id",
            "A physical movement of goods along a route.",
            (
                "purchase_order_id",
                "route_id",
                "origin_id",
                "destination_id",
                "product_id",
                "quantity",
                "carrier",
                "mode",
                "planned_departure",
                "planned_arrival",
                "actual_arrival",
                "delay_days",
                "status",
                "freight_cost",
            ),
            (
                LinkType("for_order", "PurchaseOrder", "Originating PO"),
                LinkType("delivers_to", "Warehouse", "Destination"),
                LinkType("from_supplier", "Supplier", "Origin"),
                LinkType("carries", "Product", "Product"),
            ),
            (EXPEDITE,),
            ("delay_risk",),
        ),
        ObjectType(
            "Disruption",
            "disruptions",
            "DIS-",
            "kind",
            "An external event affecting operations.",
            (
                "kind",
                "region",
                "affected_entity_id",
                "severity",
                "start_date",
                "end_date",
                "description",
                "flagged_untrusted",
            ),
            (LinkType("affects", "Supplier", "Affected suppliers"),),
            (),
            ("active",),
        ),
    ]
}

PREFIX_TO_TYPE = sorted(((t.id_prefix, t.name) for t in OBJECT_TYPES.values()), key=lambda x: -len(x[0]))


def type_of(entity_id: str) -> str | None:
    for prefix, name in PREFIX_TO_TYPE:
        if entity_id.startswith(prefix):
            return name
    return None
