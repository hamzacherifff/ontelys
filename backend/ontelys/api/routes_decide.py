"""ML, risk, optimisation, simulation, assistant and decision endpoints."""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from typing import Any, Literal

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from ontelys.core.analytics import as_of, q
from ontelys.core.config import get_settings
from ontelys.core.db import session_scope
from ontelys.core.models import Decision, OptimizationRun, SimulationRun
from ontelys.core.security import Principal, assistant_rate_limit, audit, current_principal, require_operator
from ontelys.ontology.service import _records
from ontelys.optimization.state import params_hash

router = APIRouter()
_compute_lock = threading.Semaphore(2)  # bound concurrent heavy computations (free-tier memory)


def _json(v):
    return json.loads(v) if isinstance(v, str) else v


# --------------------------------------------------------------------------- ML


@router.get("/ml/models")
def models() -> list[dict[str, Any]]:
    df = q(
        "SELECT id, model_name, version, algorithm, created_at, metrics, baselines, data_window, data_fingerprint, "
        "is_active, training_seconds FROM model_versions ORDER BY id DESC"
    )
    out = _records(df)
    for r in out:
        for k in ("metrics", "baselines", "data_window"):
            r[k] = _json(r[k])
    return out


@router.get("/ml/models/{name}")
def model_card(name: str) -> dict[str, Any]:
    df = q("SELECT * FROM model_versions WHERE model_name = :n AND is_active", n=name)
    if df.empty:
        raise HTTPException(404, "model not found or not trained")
    r = _records(df)[0]
    for k in ("params", "features", "metrics", "baselines", "data_window", "diagnostics"):
        r[k] = _json(r[k])
    r.pop("artifact_path", None)  # infrastructure detail, not exposed
    hist = q(
        "SELECT version, created_at, metrics FROM model_versions WHERE model_name = :n ORDER BY version",
        n=name,
    )
    r["history"] = [
        {"version": h["version"], "created_at": h["created_at"], "metrics": _json(h["metrics"])}
        for h in _records(hist)
    ]
    r["prediction_count"] = int(
        q("SELECT COUNT(*) AS n FROM predictions WHERE model_name = :n", n=name).iloc[0]["n"]
    )
    return r


@router.get("/ml/forecast")
def forecast(warehouse_id: str = Query(..., max_length=8), product_id: str = Query(..., max_length=9)):
    from ontelys.ml.forecast import series_view

    return series_view(warehouse_id, product_id)


@router.get("/ml/forecast/summary")
def forecast_summary() -> dict[str, Any]:
    fc = q(
        "SELECT entity_id, target_date, value, lower, upper FROM predictions WHERE model_name = 'demand_forecast'"
    )
    if fc.empty:
        return {"series": [], "total": {}}
    fc[["warehouse_id", "product_id"]] = fc["entity_id"].str.split("|", expand=True)
    tot = fc.groupby("target_date")[["value", "lower", "upper"]].sum().reset_index()
    since = (as_of() - pd.Timedelta(days=28)).date()
    recent = q(
        "SELECT warehouse_id, product_id, SUM(units) / 4.0 AS last4_avg FROM demand_daily WHERE date > :d "
        "GROUP BY warehouse_id, product_id",
        d=since,
    )
    nxt = fc[fc["target_date"] == fc["target_date"].min()][
        ["warehouse_id", "product_id", "value", "lower", "upper"]
    ]
    m = nxt.merge(recent, on=["warehouse_id", "product_id"], how="left")
    m["change_pct"] = m["value"] / m["last4_avg"].clip(lower=1) - 1
    return {
        "total": {
            "weeks": [str(x)[:10] for x in tot["target_date"]],
            "value": tot["value"].round(0).tolist(),
            "lower_sum": tot["lower"].round(0).tolist(),
            "upper_sum": tot["upper"].round(0).tolist(),
            "note": "sums of per-series bounds are NOT an 80% interval for the total (bounds do not add)",
        },
        "series": _records(m.sort_values("change_pct", ascending=False).round(3)),
    }


@router.get("/ml/shipments")
def shipment_predictions(limit: int = Query(100, ge=1, le=500)) -> list[dict[str, Any]]:
    df = q(
        "SELECT s.id, s.origin_id, s.destination_id, s.product_id, s.quantity, s.mode, s.carrier, s.status, "
        "s.planned_departure, s.planned_arrival, p.value AS p_late, p.extra FROM predictions p JOIN shipments s ON "
        "s.id = p.entity_id WHERE p.model_name = 'shipment_delay' ORDER BY p.value DESC LIMIT :n",
        n=limit,
    )
    out = _records(df)
    for r in out:
        r["extra"] = _json(r["extra"])
    return out


@router.get("/ml/anomalies")
def anomalies(detector: str | None = None, limit: int = Query(200, ge=1, le=1000)) -> list[dict[str, Any]]:
    if detector:
        df = q(
            "SELECT id, detector, entity_id, date, score, detail FROM anomalies WHERE detector = :d "
            "ORDER BY score DESC LIMIT :n",
            d=detector,
            n=limit,
        )
    else:
        df = q(
            "SELECT id, detector, entity_id, date, score, detail FROM anomalies ORDER BY score DESC LIMIT :n",
            n=limit,
        )
    out = _records(df)
    for r in out:
        r["detail"] = _json(r["detail"])
    return out


@router.post("/ml/train")
def retrain(p: Principal = Depends(require_operator)) -> dict[str, Any]:
    from ontelys.ml.registry import train_all

    audit(p.name, "ml.train")
    with _compute_lock:
        return train_all()


# --------------------------------------------------------------------------- risk


@router.get("/risk/suppliers")
def supplier_risk() -> list[dict[str, Any]]:
    from ontelys.ml.risk import WEIGHTS, latest_scores

    out = latest_scores()
    for r in out:
        r["weights"] = WEIGHTS
    return out


@router.get("/risk/inventory")
def inventory_risk(warehouse_id: str | None = None, limit: int = Query(40, ge=1, le=300)):
    from ontelys.assistant.tools import InvRiskP, t_inv_risk

    return t_inv_risk(InvRiskP(warehouse_id=warehouse_id, top=min(limit, 50)))


# --------------------------------------------------------------------------- optimisation


def _cached(model, kind: str, params: dict) -> tuple[str, Any]:
    h = params_hash(kind, params)
    with session_scope() as s:
        hit = (
            s.execute(select(model).where(model.params_hash == h).order_by(model.id.desc())).scalars().first()
        )
        return h, (hit.id, hit.result) if hit else None


@router.post("/optimize/redistribution")
def optimize_redistribution(body: dict[str, Any]) -> dict[str, Any]:
    from ontelys.optimization.redistribution import RedistributionParams, solve

    params = RedistributionParams.model_validate(body)
    h, hit = _cached(OptimizationRun, "redistribution", params.model_dump())
    if hit:
        return {"run_id": hit[0], "cached": True, **hit[1]}
    with _compute_lock:
        r = solve(params)
    with session_scope() as s:
        run = OptimizationRun(
            kind="redistribution",
            params=params.model_dump(),
            params_hash=h,
            status=r["status"],
            objective=r.get("objective"),
            result=r,
        )
        s.add(run)
        s.flush()
        return {"run_id": run.id, "cached": False, **r}


@router.post("/optimize/allocation")
def optimize_allocation(body: dict[str, Any]) -> dict[str, Any]:
    from ontelys.optimization.allocation import AllocationParams, solve

    params = AllocationParams.model_validate(body)
    h, hit = _cached(OptimizationRun, "allocation", params.model_dump())
    if hit:
        return {"run_id": hit[0], "cached": True, **hit[1]}
    with _compute_lock:
        r = solve(params)
    with session_scope() as s:
        run = OptimizationRun(
            kind="allocation",
            params=params.model_dump(),
            params_hash=h,
            status=r["status"],
            objective=r.get("objective"),
            result=r,
        )
        s.add(run)
        s.flush()
        return {"run_id": run.id, "cached": False, **r}


@router.get("/optimize/runs")
def optimization_runs(limit: int = Query(30, ge=1, le=200)) -> list[dict[str, Any]]:
    return _records(
        q(
            "SELECT id, kind, created_at, status, objective, params FROM optimization_runs ORDER BY id DESC "
            "LIMIT :n",
            n=limit,
        )
    )


# --------------------------------------------------------------------------- simulation


@router.post("/simulate")
def simulate(body: dict[str, Any]) -> dict[str, Any]:
    from ontelys.simulation.engine import SimulationParams, compare

    mitigate = bool(body.pop("mitigate", True))
    params = SimulationParams.model_validate(body)
    cap = get_settings().max_simulation_runs
    if params.n_runs > cap:
        raise HTTPException(422, f"this instance allows at most {cap} simulation runs per request")
    key = {**params.model_dump(), "mitigate": mitigate}
    h, hit = _cached(SimulationRun, "simulation", key)
    if hit:
        return {"run_id": hit[0], "cached": True, **hit[1]}
    with _compute_lock:
        r = compare(params, mitigate=mitigate)
    with session_scope() as s:
        run = SimulationRun(
            scenario=params.scenario.model_dump(),
            params_hash=h,
            seed=params.seed,
            n_runs=params.n_runs,
            result=r,
        )
        s.add(run)
        s.flush()
        return {"run_id": run.id, "cached": False, **r}


@router.get("/simulate/runs")
def simulation_runs(limit: int = Query(30, ge=1, le=200)) -> list[dict[str, Any]]:
    df = q(
        "SELECT id, created_at, scenario, seed, n_runs FROM simulation_runs ORDER BY id DESC LIMIT :n",
        n=limit,
    )
    out = _records(df)
    for r in out:
        r["scenario"] = _json(r["scenario"])
    return out


@router.get("/simulate/runs/{run_id}")
def simulation_run(run_id: int) -> dict[str, Any]:
    with session_scope() as s:
        r = s.get(SimulationRun, run_id)
        if r is None:
            raise HTTPException(404, "simulation run not found")
        return {"run_id": r.id, "cached": True, **r.result}


# --------------------------------------------------------------------------- assistant


class AskBody(BaseModel):
    question: str = Field(..., min_length=2, max_length=2000)
    history: list[dict[str, Any]] = Field(default_factory=list, max_length=20)


@router.get("/assistant/status")
def assistant_status() -> dict[str, Any]:
    from ontelys.assistant.agent import provider_status

    return provider_status()


@router.post("/assistant/ask", dependencies=[Depends(assistant_rate_limit)])
def ask(body: AskBody, p: Principal = Depends(current_principal)) -> dict[str, Any]:
    from ontelys.assistant import agent

    # Viewers may analyse but not create decisions; operators may propose (still pending human approval).
    allowed = {"read", "compute", "propose"} if p.is_operator else {"read", "compute"}
    try:
        assistant = agent.get_assistant()
    except ImportError as e:
        raise HTTPException(503, "LLM provider configured but its SDK is not installed") from e
    with _compute_lock:
        turn = assistant.answer(body.question, body.history, allowed)
    audit(
        p.name,
        "assistant.ask",
        None,
        question=body.question[:300],
        mode=turn.mode,
        tools=[c.name for c in turn.tool_calls],
        ungrounded=turn.grounding.get("ungrounded"),
    )
    out = turn.to_dict()
    out["role"] = p.role
    return out


# --------------------------------------------------------------------------- decisions


class DecisionCreate(BaseModel):
    title: str = Field(..., min_length=5, max_length=200)
    kind: Literal[
        "inventory_transfer", "supplier_reallocation", "expedite_shipment", "qualify_supplier", "other"
    ]
    payload: dict[str, Any] = Field(default_factory=dict)
    evidence: list[str] = Field(default_factory=list, max_length=20)
    expected_impact: dict[str, Any] = Field(default_factory=dict)


class Review(BaseModel):
    note: str | None = Field(None, max_length=1000)


def _decision_dict(d: Decision) -> dict[str, Any]:
    return {
        "id": d.id,
        "created_at": d.created_at.isoformat() if d.created_at else None,
        "title": d.title,
        "kind": d.kind,
        "proposed_by": d.proposed_by,
        "payload": d.payload,
        "evidence": d.evidence,
        "expected_impact": d.expected_impact,
        "status": d.status,
        "reviewed_by": d.reviewed_by,
        "reviewed_at": d.reviewed_at.isoformat() if d.reviewed_at else None,
        "review_note": d.review_note,
    }


@router.get("/decisions")
def decisions(status: str | None = None) -> list[dict[str, Any]]:
    with session_scope() as s:
        stmt = select(Decision).order_by(Decision.id.desc())
        if status:
            stmt = stmt.where(Decision.status == status)
        return [_decision_dict(d) for d in s.execute(stmt.limit(200)).scalars()]


@router.post("/decisions")
def create_decision(body: DecisionCreate, p: Principal = Depends(require_operator)) -> dict[str, Any]:
    with session_scope() as s:
        d = Decision(
            title=body.title,
            kind=body.kind,
            proposed_by="user",
            payload=body.payload,
            evidence=body.evidence,
            expected_impact=body.expected_impact,
            status="pending",
        )
        s.add(d)
        s.flush()
        out = _decision_dict(d)
    audit(p.name, "decision.created", f"decision:{out['id']}", title=body.title)
    return out


def _review(decision_id: int, status: str, p: Principal, note: str | None) -> dict[str, Any]:
    with session_scope() as s:
        d = s.get(Decision, decision_id)
        if d is None:
            raise HTTPException(404, "decision not found")
        if d.status != "pending":
            raise HTTPException(409, f"decision already {d.status}")
        d.status, d.reviewed_by, d.reviewed_at, d.review_note = (
            status,
            p.name,
            datetime.now(UTC).replace(tzinfo=None),
            note,
        )
        out = _decision_dict(d)
    audit(p.name, f"decision.{status}", f"decision:{decision_id}", note=note)
    return out


@router.post("/decisions/{decision_id}/approve")
def approve(decision_id: int, body: Review, p: Principal = Depends(require_operator)) -> dict[str, Any]:
    """Approval records the human decision. ONTELYS does not push changes to external systems."""
    return _review(decision_id, "approved", p, body.note)


@router.post("/decisions/{decision_id}/reject")
def reject(decision_id: int, body: Review, p: Principal = Depends(require_operator)) -> dict[str, Any]:
    return _review(decision_id, "rejected", p, body.note)
