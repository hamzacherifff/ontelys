"""SQLAlchemy ORM models.

Two groups of tables:

* **Operational (canonical) tables** — the unified, validated supply-chain data produced by the
  ingestion pipelines. These back the ontology.
* **Platform tables** — pipeline runs, data quality, lineage, model registry, predictions,
  optimisation/simulation runs, decisions and the audit log.

All operational rows carry ``source_id`` / ``ingested_at`` so every record is traceable to the
pipeline run that produced it (lineage at row level).
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from ontelys.core.db import Base


class _Tracked:
    ingested_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
    run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # pipeline run that last wrote the row


# --------------------------------------------------------------------------- operational


class Supplier(_Tracked, Base):
    __tablename__ = "suppliers"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    country: Mapped[str] = mapped_column(String(64))
    region: Mapped[str] = mapped_column(String(32))
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)
    tier: Mapped[int] = mapped_column(Integer)
    capacity_units_per_week: Mapped[int] = mapped_column(Integer)
    nominal_lead_time_days: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(16), default="active")


class Warehouse(_Tracked, Base):
    __tablename__ = "warehouses"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    city: Mapped[str] = mapped_column(String(64))
    region: Mapped[str] = mapped_column(String(32))
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)
    capacity_units: Mapped[int] = mapped_column(Integer)
    holding_cost_per_unit_day: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(16), default="active")


class Product(_Tracked, Base):
    __tablename__ = "products"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    category: Mapped[str] = mapped_column(String(48))
    unit_cost: Mapped[float] = mapped_column(Float)
    unit_price: Mapped[float] = mapped_column(Float)
    weight_kg: Mapped[float] = mapped_column(Float)


class Customer(_Tracked, Base):
    __tablename__ = "customers"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    segment: Mapped[str] = mapped_column(String(32))
    region: Mapped[str] = mapped_column(String(32))
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)
    home_warehouse_id: Mapped[str] = mapped_column(ForeignKey("warehouses.id"))
    service_level_target: Mapped[float] = mapped_column(Float)


class SupplierProduct(_Tracked, Base):
    __tablename__ = "supplier_products"
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.id"), primary_key=True)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id"), primary_key=True)
    unit_price: Mapped[float] = mapped_column(Float)
    min_order_qty: Mapped[int] = mapped_column(Integer)
    is_primary: Mapped[bool] = mapped_column(Boolean)


class Route(_Tracked, Base):
    """A transport lane. origin/destination are entity ids (supplier or warehouse or customer)."""

    __tablename__ = "routes"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    origin_id: Mapped[str] = mapped_column(String(16), index=True)
    origin_type: Mapped[str] = mapped_column(String(16))
    destination_id: Mapped[str] = mapped_column(String(16), index=True)
    destination_type: Mapped[str] = mapped_column(String(16))
    mode: Mapped[str] = mapped_column(String(16))
    distance_km: Mapped[float] = mapped_column(Float)
    cost_per_unit: Mapped[float] = mapped_column(Float)
    transit_days: Mapped[float] = mapped_column(Float)


class PurchaseOrder(_Tracked, Base):
    __tablename__ = "purchase_orders"
    id: Mapped[str] = mapped_column(String(24), primary_key=True)
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.id"), index=True)
    warehouse_id: Mapped[str] = mapped_column(ForeignKey("warehouses.id"), index=True)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id"), index=True)
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price: Mapped[float] = mapped_column(Float)
    order_date: Mapped[date] = mapped_column(Date, index=True)
    promised_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16))


class Shipment(_Tracked, Base):
    __tablename__ = "shipments"
    id: Mapped[str] = mapped_column(String(24), primary_key=True)
    purchase_order_id: Mapped[str | None] = mapped_column(ForeignKey("purchase_orders.id"), index=True)
    route_id: Mapped[str] = mapped_column(ForeignKey("routes.id"), index=True)
    origin_id: Mapped[str] = mapped_column(String(16), index=True)
    destination_id: Mapped[str] = mapped_column(String(16), index=True)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id"))
    quantity: Mapped[int] = mapped_column(Integer)
    carrier: Mapped[str] = mapped_column(String(32))
    mode: Mapped[str] = mapped_column(String(16))
    planned_departure: Mapped[date] = mapped_column(Date, index=True)
    planned_arrival: Mapped[date] = mapped_column(Date)
    actual_arrival: Mapped[date | None] = mapped_column(Date, nullable=True)
    delay_days: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(16), index=True)  # delivered | in_transit | planned
    freight_cost: Mapped[float | None] = mapped_column(Float, nullable=True)


class DemandDaily(_Tracked, Base):
    __tablename__ = "demand_daily"
    __table_args__ = (UniqueConstraint("date", "warehouse_id", "product_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    date: Mapped[date] = mapped_column(Date, index=True)
    warehouse_id: Mapped[str] = mapped_column(ForeignKey("warehouses.id"), index=True)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id"), index=True)
    units: Mapped[float | None] = mapped_column(Float, nullable=True)
    imputed: Mapped[bool] = mapped_column(Boolean, default=False)


class CustomerOrder(_Tracked, Base):
    __tablename__ = "customer_orders"
    id: Mapped[str] = mapped_column(String(24), primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    warehouse_id: Mapped[str] = mapped_column(ForeignKey("warehouses.id"), index=True)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id"), index=True)
    order_date: Mapped[date] = mapped_column(Date, index=True)
    quantity: Mapped[int] = mapped_column(Integer)
    revenue: Mapped[float] = mapped_column(Float)


class Inventory(_Tracked, Base):
    """Current on-hand inventory position (latest snapshot)."""

    __tablename__ = "inventory"
    warehouse_id: Mapped[str] = mapped_column(ForeignKey("warehouses.id"), primary_key=True)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id"), primary_key=True)
    on_hand: Mapped[float] = mapped_column(Float)
    safety_stock: Mapped[float] = mapped_column(Float)
    reorder_point: Mapped[float] = mapped_column(Float)
    as_of: Mapped[date] = mapped_column(Date)


class InventorySnapshot(_Tracked, Base):
    __tablename__ = "inventory_snapshots"
    __table_args__ = (UniqueConstraint("date", "warehouse_id", "product_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    date: Mapped[date] = mapped_column(Date, index=True)
    warehouse_id: Mapped[str] = mapped_column(ForeignKey("warehouses.id"), index=True)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id"))
    on_hand: Mapped[float] = mapped_column(Float)


class OperationalCost(_Tracked, Base):
    __tablename__ = "operational_costs"
    __table_args__ = (UniqueConstraint("date", "warehouse_id", "category"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    date: Mapped[date] = mapped_column(Date, index=True)
    warehouse_id: Mapped[str] = mapped_column(ForeignKey("warehouses.id"), index=True)
    category: Mapped[str] = mapped_column(String(32))
    amount: Mapped[float | None] = mapped_column(Float, nullable=True)


class Disruption(_Tracked, Base):
    __tablename__ = "disruptions"
    id: Mapped[str] = mapped_column(String(24), primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))
    region: Mapped[str] = mapped_column(String(32), index=True)
    affected_entity_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    severity: Mapped[float] = mapped_column(Float)
    start_date: Mapped[date] = mapped_column(Date, index=True)
    end_date: Mapped[date] = mapped_column(Date)
    description: Mapped[str] = mapped_column(Text)
    # Set by the ingestion layer when the free text looks like an instruction (prompt-injection guard).
    flagged_untrusted: Mapped[bool] = mapped_column(Boolean, default=False)


# --------------------------------------------------------------------------- platform


class DataSource(Base):
    __tablename__ = "data_sources"
    id: Mapped[str] = mapped_column(String(48), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))  # csv | json | rest | sql
    location: Mapped[str] = mapped_column(String(300))
    target_table: Mapped[str] = mapped_column(String(48))
    description: Mapped[str] = mapped_column(Text, default="")
    watermark: Mapped[str | None] = mapped_column(String(64), nullable=True)  # incremental cursor
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_status: Mapped[str | None] = mapped_column(String(16), nullable=True)


class PipelineRun(Base):
    __tablename__ = "pipeline_runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    pipeline: Mapped[str] = mapped_column(String(48), index=True)
    source_id: Mapped[str] = mapped_column(String(48), index=True)
    trigger: Mapped[str] = mapped_column(String(16))  # manual | scheduled | bootstrap | api
    status: Mapped[str] = mapped_column(String(16))  # running | success | skipped | failed
    started_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    rows_read: Mapped[int] = mapped_column(Integer, default=0)
    rows_valid: Mapped[int] = mapped_column(Integer, default=0)
    rows_rejected: Mapped[int] = mapped_column(Integer, default=0)
    rows_deduplicated: Mapped[int] = mapped_column(Integer, default=0)
    rows_imputed: Mapped[int] = mapped_column(Integer, default=0)
    rows_written: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    steps: Mapped[list] = mapped_column(JSON, default=list)


class QualityResult(Base):
    __tablename__ = "quality_results"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("pipeline_runs.id"), index=True)
    check_name: Mapped[str] = mapped_column(String(64))
    column_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    passed: Mapped[bool] = mapped_column(Boolean)
    severity: Mapped[str] = mapped_column(String(8))  # error | warn
    observed: Mapped[float | None] = mapped_column(Float, nullable=True)
    threshold: Mapped[float | None] = mapped_column(Float, nullable=True)
    detail: Mapped[str] = mapped_column(Text, default="")


class RejectedRow(Base):
    __tablename__ = "rejected_rows"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("pipeline_runs.id"), index=True)
    reason: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict] = mapped_column(JSON)


class LineageEdge(Base):
    __tablename__ = "lineage_edges"
    __table_args__ = (UniqueConstraint("upstream", "downstream"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    upstream: Mapped[str] = mapped_column(String(64))  # e.g. "source:erp_purchase_orders"
    downstream: Mapped[str] = mapped_column(String(64))  # e.g. "table:purchase_orders"
    transform: Mapped[str] = mapped_column(String(120))
    last_run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class ModelVersion(Base):
    __tablename__ = "model_versions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    model_name: Mapped[str] = mapped_column(String(48), index=True)
    version: Mapped[int] = mapped_column(Integer)
    algorithm: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    params: Mapped[dict] = mapped_column(JSON)
    features: Mapped[list] = mapped_column(JSON)
    metrics: Mapped[dict] = mapped_column(JSON)
    baselines: Mapped[dict] = mapped_column(JSON)
    data_window: Mapped[dict] = mapped_column(JSON)
    data_fingerprint: Mapped[str] = mapped_column(String(64))
    artifact_path: Mapped[str] = mapped_column(String(300))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    training_seconds: Mapped[float] = mapped_column(Float)
    diagnostics: Mapped[dict] = mapped_column(JSON, default=dict)


class Prediction(Base):
    __tablename__ = "predictions"
    __table_args__ = (Index("ix_pred_entity", "model_name", "entity_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    model_name: Mapped[str] = mapped_column(String(48))
    model_version_id: Mapped[int] = mapped_column(ForeignKey("model_versions.id"))
    entity_id: Mapped[str] = mapped_column(String(64))
    target_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    value: Mapped[float] = mapped_column(Float)
    lower: Mapped[float | None] = mapped_column(Float, nullable=True)
    upper: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    extra: Mapped[dict] = mapped_column(JSON, default=dict)


class AnomalyRecord(Base):
    __tablename__ = "anomalies"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    detector: Mapped[str] = mapped_column(String(32), index=True)  # cost | inventory | supplier
    entity_id: Mapped[str] = mapped_column(String(64), index=True)
    date: Mapped[date | None] = mapped_column(Date, nullable=True)
    score: Mapped[float] = mapped_column(Float)
    detail: Mapped[dict] = mapped_column(JSON)
    model_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class SupplierRiskScore(Base):
    __tablename__ = "supplier_risk_scores"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.id"), index=True)
    computed_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    score: Mapped[float] = mapped_column(Float)
    band: Mapped[str] = mapped_column(String(8))
    components: Mapped[dict] = mapped_column(JSON)


class OptimizationRun(Base):
    __tablename__ = "optimization_runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    params: Mapped[dict] = mapped_column(JSON)
    params_hash: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(16))
    objective: Mapped[float | None] = mapped_column(Float, nullable=True)
    result: Mapped[dict] = mapped_column(JSON)


class SimulationRun(Base):
    __tablename__ = "simulation_runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    scenario: Mapped[dict] = mapped_column(JSON)
    params_hash: Mapped[str] = mapped_column(String(64), index=True)
    seed: Mapped[int] = mapped_column(Integer)
    n_runs: Mapped[int] = mapped_column(Integer)
    result: Mapped[dict] = mapped_column(JSON)


class Decision(Base):
    """An action proposed by a user or the assistant. Never executed without human approval."""

    __tablename__ = "decisions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    title: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(32))
    proposed_by: Mapped[str] = mapped_column(String(32))  # user | assistant
    payload: Mapped[dict] = mapped_column(JSON)
    evidence: Mapped[list] = mapped_column(JSON, default=list)
    expected_impact: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending|approved|rejected
    reviewed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)
    actor: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(64))
    target: Mapped[str | None] = mapped_column(String(120), nullable=True)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
