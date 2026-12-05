"""Overview, data sources, pipelines, lineage, ontology and system endpoints."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import networkx as nx
import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select

from ontelys import __version__
from ontelys.core.analytics import as_of, data_version, q, scalar
from ontelys.core.config import get_settings
from ontelys.core.db import session_scope
from ontelys.core.models import PipelineRun, QualityResult, RejectedRow
from ontelys.core.security import Principal, audit, current_principal, require_operator
from ontelys.ontology import service as onto
from ontelys.ontology.schema import OBJECT_TYPES
from ontelys.pipelines.engine import dag, run_all, run_pipeline
from ontelys.pipelines.specs import SPEC_BY_NAME, SPECS

router = APIRouter()


def _records(df: pd.DataFrame) -> list[dict[str, Any]]:
    return onto._records(df)


# --------------------------------------------------------------------------- overview


@router.get("/overview")
def overview() -> dict[str, Any]:
    ref = as_of()
    d90, d28 = (ref - pd.Timedelta(days=90)).date(), (ref - pd.Timedelta(days=28)).date()
    kpi = {
        "as_of": ref.date().isoformat(),
        "revenue_28d": float(
            scalar("SELECT COALESCE(SUM(revenue), 0) FROM customer_orders WHERE order_date > :d", d=d28)
        ),
        "on_time_rate_90d": float(
            scalar(
                "SELECT AVG(CASE WHEN delay_days <= 1 THEN 1.0 ELSE 0.0 END) FROM shipments "
                "WHERE status = 'delivered' AND actual_arrival > :d",
                d=d90,
            )
            or 0
        ),
        "open_po_value": float(
            scalar(
                "SELECT COALESCE(SUM(quantity * unit_price), 0) FROM purchase_orders WHERE "
                "status IN ('open', 'shipped')"
            )
        ),
        "shipments_in_transit": int(scalar("SELECT COUNT(*) FROM shipments WHERE status = 'in_transit'")),
        "shipments_planned": int(scalar("SELECT COUNT(*) FROM shipments WHERE status = 'planned'")),
        "skus_below_safety": int(scalar("SELECT COUNT(*) FROM inventory WHERE on_hand < safety_stock")),
        "stocked_out_positions": int(scalar("SELECT COUNT(*) FROM inventory WHERE on_hand <= 0")),
        "high_risk_suppliers": int(
            scalar("SELECT COUNT(*) FROM supplier_risk_scores WHERE band = 'high'") or 0
        ),
        "active_disruptions": int(
            scalar("SELECT COUNT(*) FROM disruptions WHERE start_date <= :r AND end_date >= :r", r=ref.date())
        ),
        "anomalies_30d": int(
            scalar("SELECT COUNT(*) FROM anomalies WHERE date > :d", d=(ref - pd.Timedelta(days=30)).date())
            or 0
        ),
        "pending_decisions": int(scalar("SELECT COUNT(*) FROM decisions WHERE status = 'pending'") or 0),
    }
    dem = q("SELECT date, SUM(units) AS units FROM demand_daily GROUP BY date ORDER BY date")
    dem["date"] = pd.to_datetime(dem["date"])
    wk = dem.set_index("date")["units"].resample("W-SUN").sum().iloc[1:-1]
    sh = q("SELECT actual_arrival, delay_days FROM shipments WHERE status = 'delivered'")
    sh["actual_arrival"] = pd.to_datetime(sh["actual_arrival"])
    sh["on_time"] = (sh["delay_days"] <= 1).astype(float)
    ot = sh.set_index("actual_arrival")["on_time"].resample("W-SUN").mean().iloc[1:-1]
    costs = q("SELECT date, category, SUM(amount) AS amount FROM operational_costs GROUP BY date, category")
    costs["date"] = pd.to_datetime(costs["date"])
    cw = (
        costs.pivot_table(index="date", columns="category", values="amount")
        .resample("W-SUN")
        .sum()
        .iloc[1:-1]
    )
    risk = q(
        "SELECT r.supplier_id, s.name, r.score, r.band FROM supplier_risk_scores r JOIN suppliers s ON "
        "s.id = r.supplier_id ORDER BY r.score DESC LIMIT 6"
    )
    dis = q(
        "SELECT id, kind, region, affected_entity_id, severity, start_date, end_date, flagged_untrusted FROM "
        "disruptions WHERE end_date >= :r ORDER BY severity DESC",
        r=ref.date(),
    )
    wh = q(
        "SELECT w.id, w.name, w.region, w.lat, w.lon, w.capacity_units, COALESCE(SUM(i.on_hand), 0) AS on_hand, "
        "SUM(CASE WHEN i.on_hand < i.safety_stock THEN 1 ELSE 0 END) AS below_safety FROM warehouses w LEFT JOIN "
        "inventory i ON i.warehouse_id = w.id GROUP BY w.id, w.name, w.region, w.lat, w.lon, w.capacity_units"
    )
    sup = q(
        "SELECT s.id, s.name, s.lat, s.lon, s.region, r.score, r.band FROM suppliers s LEFT JOIN "
        "supplier_risk_scores r ON r.supplier_id = s.id"
    )
    return {
        "kpis": kpi,
        "synthetic": True,
        "series": {
            "demand_weekly": {"x": [d.date().isoformat() for d in wk.index], "y": wk.round(0).tolist()},
            "on_time_weekly": {
                "x": [d.date().isoformat() for d in ot.index],
                "y": ot.round(4).fillna(0).tolist(),
            },
            "cost_weekly": {
                "x": [d.date().isoformat() for d in cw.index],
                **{c: cw[c].round(0).fillna(0).tolist() for c in cw.columns},
            },
        },
        "top_risk_suppliers": _records(risk),
        "disruptions": _records(dis),
        "map": {"warehouses": _records(wh), "suppliers": _records(sup)},
    }


# --------------------------------------------------------------------------- sources & pipelines


@router.get("/sources")
def sources() -> list[dict[str, Any]]:
    df = q(
        "SELECT id, kind, location, target_table, description, watermark, last_run_at, last_status FROM data_sources"
    )
    by_id = {r["id"]: r for r in _records(df)}
    out = []
    for s in SPECS:
        r = by_id.get(
            s.name,
            {
                "id": s.name,
                "kind": s.source_kind,
                "location": s.location,
                "target_table": s.target_table,
                "description": s.description,
            },
        )
        r["rows_in_target"] = int(scalar(f"SELECT COUNT(*) FROM {s.target_table}"))  # noqa: S608 - static names
        r["incremental"] = bool(s.watermark_column)
        r["watermark_column"] = s.watermark_column
        r["schema"] = [
            {
                "name": c.name,
                "type": c.dtype,
                "required": c.required,
                "fk": c.fk,
                "impute": c.impute,
                "allowed": list(c.allowed) if c.allowed else None,
                "min": c.min,
                "max": c.max,
            }
            for c in s.columns
        ]
        r["key"] = list(s.key)
        out.append(r)
    return out


@router.get("/pipelines")
def pipelines() -> dict[str, Any]:
    g = dag()
    last = q(
        "SELECT r.* FROM pipeline_runs r JOIN (SELECT pipeline, MAX(id) AS id FROM pipeline_runs GROUP BY "
        "pipeline) m ON m.id = r.id"
    )
    last_by = {r["pipeline"]: r for r in _records(last)}
    ok_runs = q(
        "SELECT pipeline, MAX(finished_at) AS t FROM pipeline_runs WHERE status = 'success' GROUP BY pipeline"
    )
    ok_by = {r["pipeline"]: r["t"] for r in _records(ok_runs)}
    layer = {n: i for i, gen in enumerate(nx.topological_generations(g)) for n in gen}
    nodes = []
    for n in nx.topological_sort(g):
        s = SPEC_BY_NAME[n]
        lr = last_by.get(n, {})
        nodes.append(
            {
                "id": n,
                "kind": s.source_kind,
                "target": s.target_table,
                "status": lr.get("status", "never_run"),
                "last_run_id": lr.get("id"),
                "last_run_at": lr.get("finished_at"),
                "last_success_at": ok_by.get(n),
                "rows_written": lr.get("rows_written"),
                "rows_rejected": lr.get("rows_rejected"),
                "depth": layer[n],
            }
        )
    stats = q("SELECT status, COUNT(*) AS n FROM pipeline_runs GROUP BY status")
    return {
        "nodes": nodes,
        "edges": [{"source": a, "target": b} for a, b in g.edges()],
        "run_stats": {r["status"]: int(r["n"]) for r in _records(stats)},
    }


@router.get("/pipelines/runs")
def pipeline_runs(
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    pipeline: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    with session_scope() as s:
        stmt = select(PipelineRun).order_by(PipelineRun.id.desc())
        if pipeline:
            stmt = stmt.where(PipelineRun.pipeline == pipeline)
        if status:
            stmt = stmt.where(PipelineRun.status == status)
        rows = s.execute(stmt.offset(offset).limit(limit)).scalars().all()
        total = int(scalar("SELECT COUNT(*) FROM pipeline_runs"))
        return {"total": total, "runs": [_run_dict(r) for r in rows]}


def _run_dict(r: PipelineRun) -> dict[str, Any]:
    dur = (r.finished_at - r.started_at).total_seconds() if r.finished_at and r.started_at else None
    return {
        "id": r.id,
        "pipeline": r.pipeline,
        "trigger": r.trigger,
        "status": r.status,
        "started_at": r.started_at.isoformat() if r.started_at else None,
        "finished_at": r.finished_at.isoformat() if r.finished_at else None,
        "duration_s": dur,
        "rows_read": r.rows_read,
        "rows_valid": r.rows_valid,
        "rows_rejected": r.rows_rejected,
        "rows_deduplicated": r.rows_deduplicated,
        "rows_imputed": r.rows_imputed,
        "rows_written": r.rows_written,
        "error": r.error,
    }


@router.get("/pipelines/runs/{run_id}")
def pipeline_run(run_id: int) -> dict[str, Any]:
    with session_scope() as s:
        r = s.get(PipelineRun, run_id)
        if r is None:
            raise HTTPException(404, "run not found")
        out = _run_dict(r)
        out["steps"] = r.steps
        out["quality"] = [
            {
                "check": x.check_name,
                "column": x.column_name,
                "passed": x.passed,
                "severity": x.severity,
                "observed": x.observed,
                "threshold": x.threshold,
            }
            for x in s.execute(select(QualityResult).where(QualityResult.run_id == run_id)).scalars()
        ]
        out["rejected_samples"] = [
            {"reason": x.reason, "payload": x.payload}
            for x in s.execute(select(RejectedRow).where(RejectedRow.run_id == run_id).limit(50)).scalars()
        ]
        return out


@router.get("/quality")
def quality_summary() -> dict[str, Any]:
    """Latest data-quality results per pipeline (from the latest run that evaluated checks)."""
    df = q(
        "SELECT r.pipeline, r.id AS run_id, qr.check_name, qr.column_name, qr.passed, qr.severity, qr.observed, qr.threshold "
        "FROM quality_results qr JOIN pipeline_runs r ON r.id = qr.run_id WHERE r.id IN (SELECT MAX(r2.id) FROM "
        "pipeline_runs r2 JOIN quality_results q2 ON q2.run_id = r2.id GROUP BY r2.pipeline)"
    )
    out: dict[str, Any] = {}
    for r in _records(df):
        p = out.setdefault(r["pipeline"], {"run_id": r["run_id"], "checks": [], "passed": 0, "failed": 0})
        p["checks"].append(r)
        p["passed" if r["passed"] else "failed"] += 1
    return out


class RunRequest(BaseModel):
    pipeline: str | None = None
    force: bool = False


@router.post("/pipelines/run")
def trigger_pipeline(body: RunRequest, p: Principal = Depends(require_operator)) -> dict[str, Any]:
    if body.pipeline and body.pipeline not in SPEC_BY_NAME:
        raise HTTPException(404, "unknown pipeline")
    audit(p.name, "pipeline.run", body.pipeline or "all", force=body.force)
    if body.pipeline:
        return {"results": [run_pipeline(body.pipeline, trigger="api", force=body.force)]}
    return {"results": run_all(trigger="api", force=body.force)}


@router.get("/lineage")
def lineage() -> dict[str, Any]:
    df = q("SELECT upstream, downstream, transform, last_run_id FROM lineage_edges")
    edges = _records(df)
    # model and decision layers consume canonical tables: declared statically (documented)
    derived = [
        ("table:demand_daily", "model:demand_forecast"),
        ("table:shipments", "model:shipment_delay"),
        ("table:disruptions", "model:shipment_delay"),
        ("table:operational_costs", "model:anomaly"),
        ("table:inventory_snapshots", "model:anomaly"),
        ("model:shipment_delay", "score:supplier_risk"),
        ("table:purchase_orders", "score:supplier_risk"),
        ("model:demand_forecast", "engine:optimization"),
        ("table:inventory", "engine:optimization"),
        ("model:demand_forecast", "engine:simulation"),
        ("model:shipment_delay", "engine:simulation"),
        ("engine:optimization", "engine:simulation"),
    ]
    edges += [
        {"upstream": a, "downstream": b, "transform": "consumes", "last_run_id": None} for a, b in derived
    ]
    nodes = sorted({e["upstream"] for e in edges} | {e["downstream"] for e in edges})
    return {"nodes": [{"id": n, "layer": n.split(":")[0]} for n in nodes], "edges": edges}


# --------------------------------------------------------------------------- ontology


@router.get("/ontology/types")
def ontology_types() -> list[dict[str, Any]]:
    counts = onto.type_counts()
    return [
        {
            "name": t.name,
            "table": t.table,
            "description": t.description,
            "properties": list(t.properties),
            "links": [lk.__dict__ for lk in t.links],
            "actions": [a.__dict__ for a in t.actions],
            "metrics": list(t.metrics),
            "count": counts.get(t.name, 0),
        }
        for t in OBJECT_TYPES.values()
    ]


@router.get("/ontology/search")
def ontology_search(q_: str = Query(..., alias="q", min_length=1, max_length=64)) -> list[dict[str, Any]]:
    return onto.search(q_)


@router.get("/ontology/objects/{type_name}")
def ontology_list(type_name: str, limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0)):
    t = OBJECT_TYPES.get(type_name)
    if t is None:
        raise HTTPException(404, "unknown type")
    cols = ", ".join(["id", *[p for p in t.properties if p != "id"]])
    order = "id DESC" if type_name in ("PurchaseOrder", "Shipment") else "id"
    df = q(f"SELECT {cols} FROM {t.table} ORDER BY {order} LIMIT :n OFFSET :o", n=limit, o=offset)  # noqa: S608
    if type_name == "Disruption":
        df["description"] = df["description"].str.slice(0, 300)
    return {"type": type_name, "total": onto.type_counts()[type_name], "rows": _records(df)}


def _entity_or_404(fn, *a, **k):
    try:
        return fn(*a, **k)
    except onto.EntityNotFound as e:
        raise HTTPException(404, f"entity not found: {e}") from e


@router.get("/ontology/entities/{entity_id}")
def entity(entity_id: str) -> dict[str, Any]:
    t, props = _entity_or_404(onto.get_properties, entity_id)
    return {
        "id": entity_id,
        "type": t,
        "properties": props,
        "metrics": onto.get_metrics(entity_id),
        "links": onto.get_links(entity_id),
        "events": onto.get_events(entity_id),
        "actions": [a.__dict__ for a in OBJECT_TYPES[t].actions],
    }


@router.get("/ontology/entities/{entity_id}/graph")
def entity_graph(entity_id: str, depth: int = Query(1, ge=1, le=3)) -> dict[str, Any]:
    return _entity_or_404(onto.neighborhood, entity_id, depth)


@router.get("/ontology/graph")
def graph_overview() -> dict[str, Any]:
    return onto.overview_graph()


@router.get("/ontology/path")
def graph_path(a: str = Query(..., max_length=24), b: str = Query(..., max_length=24)) -> dict[str, Any]:
    return {"path": _entity_or_404(onto.shortest_path, a, b)}


@router.get("/ontology/critical")
def critical() -> dict[str, Any]:
    return {"betweenness": onto.critical_nodes(), "dependencies": onto.dependency_summary()}


@router.get("/ontology/impact/{supplier_id}")
def impact(supplier_id: str, days: int = Query(21, ge=1, le=120)) -> dict[str, Any]:
    return _entity_or_404(onto.supplier_impact, supplier_id, days)


# --------------------------------------------------------------------------- system & mock feed


@router.get("/system")
def system(p: Principal = Depends(current_principal)) -> dict[str, Any]:
    from ontelys.assistant.agent import provider_status

    s = get_settings()
    models = q("SELECT model_name, version, created_at, training_seconds FROM model_versions WHERE is_active")
    tables = {
        t: int(scalar(f"SELECT COUNT(*) FROM {t}"))  # noqa: S608 - names come from the static tuple below
        for t in (
            "suppliers",
            "warehouses",
            "products",
            "customers",
            "purchase_orders",
            "shipments",
            "demand_daily",
            "inventory_snapshots",
            "customer_orders",
            "operational_costs",
            "disruptions",
            "pipeline_runs",
            "predictions",
            "decisions",
            "audit_log",
        )
    }
    manifest_path = s.data_dir / "MANIFEST.json"
    return {
        "version": __version__,
        "environment": s.env,
        "database": "postgresql" if s.database_url.startswith("postgres") else "sqlite",
        "data_version": data_version(),
        "as_of": as_of().date().isoformat(),
        "row_counts": tables,
        "active_models": _records(models),
        "assistant": provider_status(),
        "write_actions_enabled": s.operator_token is not None,
        "max_simulation_runs": s.max_simulation_runs,
        "role": p.role,
        "scheduler": {"enabled": s.scheduler_enabled, "interval_minutes": s.scheduler_interval_minutes},
        "dataset": json.loads(manifest_path.read_text()) if manifest_path.exists() else None,
        "synthetic_data": True,
        "server_time": datetime.now(UTC).replace(tzinfo=None).isoformat() + "Z",
    }


@router.get("/audit")
def audit_log(limit: int = Query(100, ge=1, le=500)) -> list[dict[str, Any]]:
    return _records(
        q("SELECT id, at, actor, action, target, detail FROM audit_log ORDER BY id DESC LIMIT :n", n=limit)
    )


@router.get("/mock/feeds/{name}")
def mock_feed(name: str, page: int = Query(1, ge=1, le=100), since: str | None = Query(None, max_length=10)):
    """SYNTHETIC external feed used by the REST connector (documented mock)."""
    from ontelys.pipelines.mock_feed import fetch_page

    try:
        return fetch_page(name, page, since)
    except KeyError as e:
        raise HTTPException(404, "unknown feed") from e
