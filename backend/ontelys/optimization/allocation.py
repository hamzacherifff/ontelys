r"""Supplier allocation as a mixed-integer program (SCIP).

For a planning period of ``weeks`` weeks, decide how much of each product each supplier ships to each
warehouse, trading off purchase price, transport cost, delay risk and diversification.

Variables
    q[s,p,w] >= 0  units bought from supplier s for product p delivered to warehouse w
    y[s,p,w] in {0,1}  lane used (needed for minimum order quantity and fixed ordering cost)
    u[p,w]   >= 0  unmet demand (very expensive, keeps the model feasible unless SL is hard)

Objective
    min  sum (price + transport*weight + risk_penalty) * q  +  F * y  +  pen * u
    risk_penalty = lambda * late_rate(s) * price   (expected cost of disruption, lambda configurable)

Constraints
    demand        sum_s q[s,p,w] + u[p,w] = need[p,w]
    capacity      sum_{p,w} q[s,p,w] <= weekly capacity * weeks * availability(s)
    MOQ / linking MOQ * y <= q <= need * y
    diversify     sum_w q[s,p,w] <= max_share * sum_w need[p,w]    (only if >= 2 suppliers available)
    service       sum (1 - late_rate) * q >= target * sum need     (optional on-time fulfilment target)

``need`` is forecast demand over the period plus safety-stock top-up minus inventory position.
Baseline: the incumbent policy (100% primary supplier), costed under the same assumptions.
"""

from __future__ import annotations

import time
from typing import Any

import numpy as np
from ortools.linear_solver import pywraplp
from pydantic import BaseModel, Field

from ontelys.optimization.state import PlanningState, ProductId, Scenario, load_state

FIXED_ORDER_COST = 250.0
UNMET_PENALTY_MULT = 3.0  # x unit price


class AllocationParams(BaseModel):
    weeks: int = Field(4, ge=1, le=12)
    risk_aversion: float = Field(0.5, ge=0, le=5)  # lambda
    max_supplier_share: float = Field(0.8, ge=0.3, le=1.0)
    min_on_time_rate: float | None = Field(None, ge=0.5, le=0.99)
    product_ids: list[ProductId] | None = Field(None, max_length=40)
    time_limit_s: int = Field(20, ge=1, le=60)
    scenario: Scenario = Field(default_factory=Scenario)


def _need(st: PlanningState, weeks: int) -> np.ndarray:
    H = weeks * 7
    pos = st.on_hand.copy()
    wi = {w: i for i, w in enumerate(st.w_ids)}
    pj = {p: j for j, p in enumerate(st.p_ids)}
    for r in st.inbound[~st.inbound["cancelled"]].itertuples(index=False):
        if r.destination_id in wi and r.product_id in pj:
            pos[wi[r.destination_id], pj[r.product_id]] += r.quantity
    return np.maximum(0, st.daily_mu * H + st.safety - pos)  # (W, P)


def solve(params: AllocationParams, st: PlanningState | None = None) -> dict[str, Any]:
    t0 = time.perf_counter()
    st = st or load_state(params.scenario)
    need = _need(st, params.weeks)
    wi = {w: i for i, w in enumerate(st.w_ids)}
    pj = {p: j for j, p in enumerate(st.p_ids)}
    products = [p for p in (params.product_ids or st.p_ids) if p in pj]
    src = st.sourcing[st.sourcing["product_id"].isin(products)].copy()
    cap = {r.id: r.capacity_units_per_week * params.weeks for r in st.suppliers.itertuples(index=False)}
    avail_frac = {
        s: (
            max(0.0, 1 - params.scenario.failure_days / (7 * params.weeks))
            if s in params.scenario.failed_suppliers
            else 1.0
        )
        for s in cap
    }

    solver = pywraplp.Solver.CreateSolver("SCIP")
    solver.SetTimeLimit(params.time_limit_s * 1000)
    q, y, unit = {}, {}, {}
    for r in src.itertuples(index=False):
        n = need[wi[r.warehouse_id], pj[r.product_id]]
        if n <= 0 or avail_frac[r.supplier_id] <= 0:
            continue
        k = (r.supplier_id, r.product_id, r.warehouse_id)
        q[k] = solver.NumVar(0, float(n), f"q_{'_'.join(k)}")
        y[k] = solver.BoolVar(f"y_{'_'.join(k)}")
        price = float(r.unit_price)
        unit[k] = dict(
            price=price,
            transport=float(r.cost_per_unit) * float(st.weight[pj[r.product_id]]),
            risk=params.risk_aversion * float(r.late_rate) * price,
            late_rate=float(r.late_rate),
            moq=float(r.min_order_qty),
            lead_days=float(r.transit_days),
        )
        solver.Add(q[k] >= min(unit[k]["moq"], float(n)) * y[k])
        solver.Add(q[k] <= float(n) * y[k])
    u = {}
    for p in products:
        for w in st.w_ids:
            n = float(need[wi[w], pj[p]])
            if n <= 0:
                continue
            u[p, w] = solver.NumVar(0, n, f"u_{p}_{w}")
            solver.Add(sum(q[k] for k in q if k[1] == p and k[2] == w) + u[p, w] == n)
    cons = {}
    for s, c in cap.items():
        terms = [q[k] for k in q if k[0] == s]
        if terms:
            cons[f"capacity:{s}"] = solver.Add(sum(terms) <= c * avail_frac[s])
    for p in products:
        sups = {k[0] for k in q if k[1] == p}
        if len(sups) >= 2:
            tot = float(need[:, pj[p]].sum())
            for s in sups:
                solver.Add(sum(q[k] for k in q if k[0] == s and k[1] == p) <= params.max_supplier_share * tot)
    if params.min_on_time_rate is not None and q:
        # on-time *fulfilment of demand*: unmet units count as not on time, so the target cannot be met
        # trivially by buying nothing
        total_need = float(sum(need[wi[w], pj[p]] for p in products for w in st.w_ids))
        cons["service_level"] = solver.Add(
            sum((1 - unit[k]["late_rate"]) * q[k] for k in q) >= params.min_on_time_rate * total_need
        )
    price_of = {p: float(st.price[pj[p]]) for p in products}
    obj = (
        sum((unit[k]["price"] + unit[k]["transport"] + unit[k]["risk"]) * q[k] for k in q)
        + FIXED_ORDER_COST * sum(y.values())
        + sum(UNMET_PENALTY_MULT * price_of[p] * u[p, w] for (p, w) in u)
    )
    solver.Minimize(obj)
    status = solver.Solve()
    status_name = {
        pywraplp.Solver.OPTIMAL: "OPTIMAL",
        pywraplp.Solver.FEASIBLE: "FEASIBLE (time limit)",
        pywraplp.Solver.INFEASIBLE: "INFEASIBLE",
    }.get(status, "NOT_SOLVED")

    baseline = _incumbent(st, src, need, products, cap, avail_frac, params)
    out: dict[str, Any] = {
        "status": status_name,
        "weeks": params.weeks,
        "scenario_notes": st.notes,
        "baseline": baseline,
        "model": {
            "solver": "SCIP (MIP)",
            "variables": solver.NumVariables(),
            "constraints": solver.NumConstraints(),
            "objective": "minimize purchase + transport + risk penalty + fixed order cost + unmet penalty",
            "constraint_families": [
                "demand balance per product/warehouse",
                "supplier capacity x availability",
                "MOQ and lane activation (binary)",
                f"diversification: <= {params.max_supplier_share:.0%} per supplier",
                *([f"on-time rate >= {params.min_on_time_rate:.0%}"] if params.min_on_time_rate else []),
            ],
        },
        "solve_ms": round((time.perf_counter() - t0) * 1000, 1),
    }
    if status_name in ("INFEASIBLE", "NOT_SOLVED"):
        if params.min_on_time_rate is not None:
            relaxed = solve(params.model_copy(update={"min_on_time_rate": None}), st)
            out["diagnosis"] = (
                f"An on-time fulfilment rate of {params.min_on_time_rate:.0%} cannot be met with "
                f"the available suppliers' reliability and capacity; the cost-optimal plan without "
                f"that target achieves {relaxed['optimized']['expected_on_time_rate']:.1%} on-time "
                f"for the volume it buys."
            )
        return out
    lines, by_sup = [], {}
    for k, var in q.items():
        v = var.solution_value()
        if v > 0.5:
            uc = unit[k]
            lines.append(
                {
                    "supplier_id": k[0],
                    "product_id": k[1],
                    "warehouse_id": k[2],
                    "units": round(v, 1),
                    "unit_price": uc["price"],
                    "unit_transport": round(uc["transport"], 3),
                    "late_rate": round(uc["late_rate"], 3),
                    "lead_days": uc["lead_days"],
                    "cost": round(v * (uc["price"] + uc["transport"]), 2),
                }
            )
            by_sup[k[0]] = by_sup.get(k[0], 0) + v
    unmet = sum(v.solution_value() for v in u.values())
    purchase = sum(l_["cost"] for l_ in lines)
    vol = sum(l_["units"] for l_ in lines) or 1
    opt = {
        "purchase_and_transport": round(purchase, 2),
        "orders": len(lines),
        "fixed_order_cost": round(FIXED_ORDER_COST * len(lines), 2),
        "unmet_units": round(unmet, 1),
        "expected_on_time_rate": sum((1 - l_["late_rate"]) * l_["units"] for l_ in lines) / vol,
        "expected_late_units": round(sum(l_["late_rate"] * l_["units"] for l_ in lines), 1),
        "supplier_volume": {k: round(v, 1) for k, v in sorted(by_sup.items(), key=lambda x: -x[1])},
    }
    opt["total_cost_ex_risk"] = round(
        purchase
        + opt["fixed_order_cost"]
        + sum(UNMET_PENALTY_MULT * price_of[p] * u[p, w].solution_value() for (p, w) in u),
        2,
    )
    out.update(
        objective=round(solver.Objective().Value(), 2),
        optimized=opt,
        allocations=sorted(lines, key=lambda r: -r["cost"])[:300],
        mip_gap=_gap(solver),
        savings_vs_baseline=round(baseline["total_cost_ex_risk"] - opt["total_cost_ex_risk"], 2),
        tradeoffs=[
            f"Expected late units: {opt['expected_late_units']:,.0f} vs {baseline['expected_late_units']:,.0f} "
            "under the incumbent policy.",
            f"Unmet demand: {opt['unmet_units']:,.0f} vs {baseline['unmet_units']:,.0f} units.",
            "Shadow prices are not reported for MIPs (duals are undefined with integer variables).",
        ],
    )
    return out


def _gap(solver) -> float | None:
    try:
        best = solver.Objective().BestBound()
        val = solver.Objective().Value()
        return round(abs(val - best) / max(abs(val), 1e-9), 6)
    except Exception:  # noqa: BLE001
        return None


def _incumbent(st, src, need, products, cap, avail_frac, params) -> dict[str, Any]:
    """Incumbent policy: everything from the primary supplier (if available), capacity-limited, no rerouting."""
    pj = {p: j for j, p in enumerate(st.p_ids)}
    wi = {w: i for i, w in enumerate(st.w_ids)}
    left = {s: c * avail_frac[s] for s, c in cap.items()}
    purchase, late, unmet, orders, vol, unmet_cost = 0.0, 0.0, 0.0, 0, 0.0, 0.0
    prim = src[src["is_primary"].astype(bool)]
    for p in products:
        for w in st.w_ids:
            n = float(need[wi[w], pj[p]])
            if n <= 0:
                continue
            r = prim[(prim["product_id"] == p) & (prim["warehouse_id"] == w)]
            if r.empty:
                unmet += n
                unmet_cost += UNMET_PENALTY_MULT * float(st.price[pj[p]]) * n
                continue
            r = r.iloc[0]
            got = min(n, left.get(r["supplier_id"], 0))
            left[r["supplier_id"]] = left.get(r["supplier_id"], 0) - got
            unmet += n - got
            unmet_cost += UNMET_PENALTY_MULT * float(st.price[pj[p]]) * (n - got)
            if got > 0:
                orders += 1
                vol += got
                purchase += got * (
                    float(r["unit_price"]) + float(r["cost_per_unit"]) * float(st.weight[pj[p]])
                )
                late += got * float(r["late_rate"])
    total = purchase + FIXED_ORDER_COST * orders + unmet_cost
    return {
        "policy": "incumbent: 100% primary supplier",
        "purchase_and_transport": round(purchase, 2),
        "orders": orders,
        "unmet_units": round(unmet, 1),
        "expected_late_units": round(late, 1),
        "expected_on_time_rate": 1 - late / max(vol, 1),
        "total_cost_ex_risk": round(total, 2),
    }
