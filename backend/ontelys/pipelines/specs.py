"""Declarative pipeline specifications: one spec per source -> canonical table.

A spec states *what* the data must look like; the engine (``engine.py``) decides *how* to
enforce it. Adding a new source is a matter of adding a spec here.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

import polars as pl


@dataclass(frozen=True)
class Column:
    name: str
    dtype: str  # str | int | float | bool | date
    required: bool = True
    min: float | None = None
    max: float | None = None
    allowed: tuple[str, ...] | None = None
    lower: bool = False  # normalise to lower case
    fk: str | None = None  # "table.column" referential integrity
    impute: str | None = None  # "series_median" | "lookup:<name>" | "constant:<value>"
    source: str | None = None  # rename from source column


@dataclass(frozen=True)
class QualityRule:
    name: str
    expr: Callable[[pl.DataFrame], float]  # returns observed metric
    op: str  # "<=" | ">="
    threshold: float
    severity: str = "warn"  # "error" fails the run


@dataclass
class PipelineSpec:
    name: str
    source_kind: str
    location: str
    target_table: str
    key: tuple[str, ...]
    columns: tuple[Column, ...]
    description: str = ""
    depends_on: tuple[str, ...] = ()
    record_path: str | None = None
    query: str | None = None
    watermark_column: str | None = None
    rules: tuple[QualityRule, ...] = ()
    series_keys: tuple[str, ...] = ()  # grouping for series_median imputation
    post: Callable[[pl.DataFrame], pl.DataFrame] | None = None
    flag_injection_column: str | None = None
    extra: dict = field(default_factory=dict)


def null_rate(col: str) -> Callable[[pl.DataFrame], float]:
    return lambda df: float(df[col].null_count() / max(len(df), 1)) if col in df.columns else 0.0


INJECTION_PATTERNS = re.compile(
    r"(ignore (all )?(previous|prior|above) instructions|disregard .*instructions|you are now|"
    r"system prompt|approve (every|all)|execute|run the following|<\s*/?\s*(system|assistant)\s*>)",
    re.IGNORECASE,
)


def looks_like_injection(text: str | None) -> bool:
    return bool(text and INJECTION_PATTERNS.search(text))


C = Column
SPECS: list[PipelineSpec] = [
    PipelineSpec(
        "suppliers",
        "csv",
        "erp/suppliers.csv",
        "suppliers",
        ("id",),
        (
            C("id", "str"),
            C("name", "str"),
            C("country", "str"),
            C("region", "str"),
            C("lat", "float", min=-90, max=90),
            C("lon", "float", min=-180, max=180),
            C("tier", "int", min=1, max=3),
            C("capacity_units_per_week", "int", min=1),
            C("nominal_lead_time_days", "float", min=0),
            C("status", "str", lower=True),
        ),
        "ERP supplier master data",
    ),
    PipelineSpec(
        "warehouses",
        "csv",
        "erp/warehouses.csv",
        "warehouses",
        ("id",),
        (
            C("id", "str"),
            C("name", "str"),
            C("city", "str"),
            C("region", "str"),
            C("lat", "float", min=-90, max=90),
            C("lon", "float", min=-180, max=180),
            C("capacity_units", "int", min=1),
            C("holding_cost_per_unit_day", "float", min=0),
            C("status", "str", lower=True),
        ),
        "ERP warehouse master data",
    ),
    PipelineSpec(
        "products",
        "csv",
        "erp/products.csv",
        "products",
        ("id",),
        (
            C("id", "str"),
            C("name", "str"),
            C("category", "str"),
            C("unit_cost", "float", min=0),
            C("unit_price", "float", min=0),
            C("weight_kg", "float", min=0),
        ),
        "ERP product catalogue",
        rules=(
            QualityRule(
                "price_below_cost_rate",
                lambda df: float((df["unit_price"] < df["unit_cost"]).mean() or 0),  # type: ignore[arg-type]
                "<=",
                0.0,
            ),
        ),
    ),
    PipelineSpec(
        "customers",
        "json",
        "crm/customers.json",
        "customers",
        ("id",),
        (
            C("id", "str"),
            C("name", "str"),
            C("segment", "str"),
            C("region", "str"),
            C("lat", "float", min=-90, max=90),
            C("lon", "float", min=-180, max=180),
            C("home_warehouse_id", "str", fk="warehouses.id"),
            C("service_level_target", "float", min=0.5, max=1.0),
        ),
        "CRM export (JSON)",
        depends_on=("warehouses",),
        record_path="customers",
    ),
    PipelineSpec(
        "supplier_products",
        "csv",
        "erp/supplier_products.csv",
        "supplier_products",
        ("supplier_id", "product_id"),
        (
            C("supplier_id", "str", fk="suppliers.id"),
            C("product_id", "str", fk="products.id"),
            C("unit_price", "float", min=0),
            C("min_order_qty", "int", min=1),
            C("is_primary", "bool"),
        ),
        "Sourcing matrix",
        depends_on=("suppliers", "products"),
    ),
    PipelineSpec(
        "routes",
        "csv",
        "tms/routes.csv",
        "routes",
        ("id",),
        (
            C("id", "str"),
            C("origin_id", "str"),
            C("origin_type", "str"),
            C("destination_id", "str"),
            C("destination_type", "str"),
            C("mode", "str", allowed=("sea", "air", "road", "rail"), lower=True),
            C("distance_km", "float", min=0),
            C("cost_per_unit", "float", min=0),
            C("transit_days", "float", min=0),
        ),
        "Transport lanes (TMS)",
        depends_on=("suppliers", "warehouses", "customers"),
    ),
    PipelineSpec(
        "purchase_orders",
        "csv",
        "erp/purchase_orders.csv",
        "purchase_orders",
        ("id",),
        (
            C("id", "str"),
            C("supplier_id", "str", fk="suppliers.id"),
            C("warehouse_id", "str", fk="warehouses.id"),
            C("product_id", "str", fk="products.id"),
            C("quantity", "int", min=1),
            C("unit_price", "float", min=0, impute="lookup:supplier_price"),
            C("order_date", "date"),
            C("promised_date", "date"),
            C("status", "str", lower=True, allowed=("open", "shipped", "received", "cancelled")),
        ),
        "ERP purchase orders (CSV with known defects)",
        depends_on=("suppliers", "warehouses", "products", "supplier_products"),
    ),
    PipelineSpec(
        "shipments",
        "json",
        "tms/shipments.json",
        "shipments",
        ("id",),
        (
            C("id", "str"),
            C("purchase_order_id", "str", required=False, fk="purchase_orders.id"),
            C("route_id", "str", fk="routes.id"),
            C("origin_id", "str"),
            C("destination_id", "str"),
            C("product_id", "str", fk="products.id"),
            C("quantity", "int", min=1),
            C("carrier", "str"),
            C("mode", "str", lower=True),
            C("planned_departure", "date"),
            C("planned_arrival", "date"),
            C("actual_arrival", "date", required=False),
            C("delay_days", "float", required=False),
            C("status", "str", lower=True, allowed=("planned", "in_transit", "delivered")),
            C("freight_cost", "float", required=False, min=0),
        ),
        "Carrier tracking export (JSON, incremental on updated_at)",
        depends_on=("purchase_orders", "routes"),
        watermark_column="updated_at",
        rules=(
            QualityRule(
                "delivered_without_arrival",
                lambda df: float(((df["status"] == "delivered") & df["actual_arrival"].is_null()).sum()),
                "<=",
                0,
                "error",
            ),
        ),
    ),
    PipelineSpec(
        "demand_daily",
        "sql",
        "legacy_wms.sqlite",
        "demand_daily",
        ("date", "warehouse_id", "product_id"),
        (
            C("date", "date"),
            C("warehouse_id", "str", fk="warehouses.id"),
            C("product_id", "str", fk="products.id"),
            C("units", "float", min=0, impute="series_median"),
        ),
        "Legacy WMS daily demand (SQL, incremental on date)",
        depends_on=("warehouses", "products"),
        query="SELECT date, warehouse_id, product_id, units FROM demand_daily",
        watermark_column="date",
        series_keys=("warehouse_id", "product_id"),
        rules=(QualityRule("units_missing_rate", null_rate("units"), "<=", 0.05),),
    ),
    PipelineSpec(
        "inventory_snapshots",
        "sql",
        "legacy_wms.sqlite",
        "inventory_snapshots",
        ("date", "warehouse_id", "product_id"),
        (
            C("date", "date"),
            C("warehouse_id", "str", fk="warehouses.id"),
            C("product_id", "str", fk="products.id"),
            C("on_hand", "float", min=0),
        ),
        "Weekly inventory snapshots (SQL, incremental)",
        depends_on=("warehouses", "products"),
        query="SELECT date, warehouse_id, product_id, on_hand FROM inventory_snapshots",
        watermark_column="date",
    ),
    PipelineSpec(
        "inventory",
        "sql",
        "legacy_wms.sqlite",
        "inventory",
        ("warehouse_id", "product_id"),
        (
            C("warehouse_id", "str", fk="warehouses.id"),
            C("product_id", "str", fk="products.id"),
            C("on_hand", "float", min=0),
            C("safety_stock", "float", min=0),
            C("reorder_point", "float", min=0),
            C("as_of", "date"),
        ),
        "Current inventory positions (SQL, full refresh)",
        depends_on=("warehouses", "products"),
        query="SELECT warehouse_id, product_id, on_hand, safety_stock, reorder_point, as_of FROM inventory_positions",
    ),
    PipelineSpec(
        "customer_orders",
        "sql",
        "legacy_wms.sqlite",
        "customer_orders",
        ("id",),
        (
            C("id", "str"),
            C("customer_id", "str", fk="customers.id"),
            C("warehouse_id", "str", fk="warehouses.id"),
            C("product_id", "str", fk="products.id"),
            C("order_date", "date"),
            C("quantity", "int", min=1),
            C("revenue", "float", min=0),
        ),
        "Customer orders, last 12 weeks (SQL, incremental)",
        depends_on=("customers", "products", "warehouses"),
        query="SELECT id, customer_id, warehouse_id, product_id, order_date, quantity, revenue FROM customer_orders",
        watermark_column="order_date",
    ),
    PipelineSpec(
        "operational_costs",
        "csv",
        "finance/operational_costs.csv",
        "operational_costs",
        ("date", "warehouse_id", "category"),
        (
            C("date", "date"),
            C("warehouse_id", "str", fk="warehouses.id"),
            C("category", "str", lower=True, allowed=("labor", "energy", "transport", "maintenance")),
            C("amount", "float", required=False, min=0),
        ),
        "Finance cost ledger (CSV). Missing amounts are kept NULL, never silently filled.",
        depends_on=("warehouses",),
        rules=(QualityRule("amount_missing_rate", null_rate("amount"), "<=", 0.02),),
    ),
    PipelineSpec(
        "disruptions",
        "rest",
        "internal://disruptions-feed",
        "disruptions",
        ("id",),
        (
            C("id", "str"),
            C("kind", "str", lower=True),
            C("region", "str"),
            C("affected_entity_id", "str", required=False),
            C("severity", "float", min=0, max=1),
            C("start_date", "date"),
            C("end_date", "date"),
            C("description", "str"),
        ),
        "External disruption feed (REST, paginated; mock in demo)",
        flag_injection_column="description",
    ),
]

SPEC_BY_NAME = {s.name: s for s in SPECS}
