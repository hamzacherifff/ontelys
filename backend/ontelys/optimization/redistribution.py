r"""Inventory redistribution as a linear program (GLOP).

Decision variables
    x[i,j,p] >= 0   units of product p transferred from warehouse i to j (lane transit <= horizon/2)
    s[j,p]   >= 0   unmet demand (shortage) at j for p over the horizon

Parameters (horizon H days)
    D[j,p]  = H * forecast daily demand          A[j,p] = on_hand + expected on-time inbound
    S[i,p]  = max(0, A - D - k * safety)          (surplus that may leave without endangering i)
    c[i,j,p]= lane cost per kg * weight + handling  pen[p] = margin + goodwill (lost-sale penalty)

Objective
    min  sum c*x + sum pen*s

Constraints
    (supply)    sum_j x[i,j,p] <= S[i,p]                         for all i,p
    (shortage)  s[j,p] >= D[j,p] - A[j,p] - sum_i x[i,j,p]       for all j,p
    (capacity)  sum_p (A[j,p] + in - out) <= capacity_j            for all j
    (service)   sum s <= (1 - SL) * sum D            optional hard fill-rate target -> may be infeasible
    (budget)    sum c*x <= B                         optional

Because only surplus can leave a site, a transfer can never create a shortage at its origin.
The LP is solved to optimality; dual values of the capacity and service constraints are reported
as shadow prices (marginal value of one more unit of capacity / one more point of service).
"""

from __future__ import annotations

import time
from typing import Any

import numpy as np
from ortools.linear_solver import pywraplp
from pydantic import BaseModel, Field

from ontelys.optimization.state import PlanningState, Scenario, WarehouseId, load_state

HANDLING_PER_UNIT = 0.35
GOODWILL_FRACTION = 0.25


class RedistributionParams(BaseModel):
    horizon_days: int = Field(14, ge=3, le=60)
    keep_safety_factor: float = Field(1.0, ge=0, le=3)
    min_service_level: float | None = Field(None, ge=0.5, le=1.0)
    transfer_budget: float | None = Field(None, ge=0)
    warehouse_ids: list[WarehouseId] | None = Field(
        None, max_length=8
    )  # restrict to transfers touching these warehouses
    scenario: Scenario = Field(default_factory=Scenario)


def _expected_available(st: PlanningState, H: int) -> np.ndarray:
    A = st.on_hand.copy()
    wi = {w: i for i, w in enumerate(st.w_ids)}
    pj = {p: j for j, p in enumerate(st.p_ids)}
    inb = st.inbound[(~st.inbound["cancelled"]) & (st.inbound["day"] <= H)]
    for r in inb.itertuples(index=False):
        if r.destination_id in wi and r.product_id in pj:
            # expected value: a late shipment near the horizon end may miss it; weight by on-time probability
            w = 1.0 if r.day <= H - 7 else 1 - r.p_late
            A[wi[r.destination_id], pj[r.product_id]] += r.quantity * w
    for w in st.scenario.closed_warehouses:
        if w in wi:  # a closed site cannot ship out; demand there is handled by the simulator
            A[wi[w]] *= max(0.0, 1 - st.scenario.closure_days / H)
    return A


def solve(params: RedistributionParams, st: PlanningState | None = None) -> dict[str, Any]:
    t0 = time.perf_counter()
    st = st or load_state(params.scenario)
    H = params.horizon_days
    W, P = st.on_hand.shape
    D = st.daily_mu * H
    A = _expected_available(st, H)
    S = np.maximum(0, A - D - params.keep_safety_factor * st.safety)
    pen = (st.price - st.unit_cost) + GOODWILL_FRACTION * st.price
    closed = {st.idx_w(w) for w in st.scenario.closed_warehouses if w in st.w_ids}
    focus = {st.idx_w(w) for w in (params.warehouse_ids or []) if w in st.w_ids}

    solver = pywraplp.Solver.CreateSolver("GLOP")
    x: dict[tuple[int, int, int], Any] = {}
    cost: dict[tuple[int, int, int], float] = {}
    for i in range(W):
        for j in range(W):
            if i == j or i in closed or not np.isfinite(st.lane_days[i, j]) or st.lane_days[i, j] > H / 2:
                continue
            if focus and i not in focus and j not in focus:
                continue
            for p in range(P):
                if S[i, p] > 0.5 and D[j, p] > A[j, p]:
                    x[i, j, p] = solver.NumVar(0, float(S[i, p]), f"x_{i}_{j}_{p}")
                    cost[i, j, p] = st.lane_cost[i, j] * st.weight[p] + HANDLING_PER_UNIT
    s = {(j, p): solver.NumVar(0, float(D[j, p]), f"s_{j}_{p}") for j in range(W) for p in range(P)}

    cons: dict[str, Any] = {}
    for i in range(W):
        for p in range(P):
            out = [x[k] for k in x if k[0] == i and k[2] == p]
            if out:
                solver.Add(sum(out) <= float(S[i, p]))
    for j in range(W):
        for p in range(P):
            inn = [x[k] for k in x if k[1] == j and k[2] == p]
            solver.Add(s[j, p] + sum(inn) >= float(D[j, p] - A[j, p]))
    for j in range(W):
        net = sum(x[k] for k in x if k[1] == j) - sum(x[k] for k in x if k[0] == j)
        cons[f"capacity:{st.w_ids[j]}"] = solver.Add(net <= max(0.0, float(st.capacity[j] - A[j].sum())))
    total_D = float(D.sum())
    if params.min_service_level is not None:
        cons["service_level"] = solver.Add(sum(s.values()) <= (1 - params.min_service_level) * total_D)
    transfer_cost = sum(cost[k] * x[k] for k in x)
    if params.transfer_budget is not None and x:
        cons["budget"] = solver.Add(transfer_cost <= params.transfer_budget)
    shortage_cost = sum(float(pen[p]) * s[j, p] for (j, p) in s)
    solver.Minimize(transfer_cost + shortage_cost)
    status = solver.Solve()
    status_name = {
        pywraplp.Solver.OPTIMAL: "OPTIMAL",
        pywraplp.Solver.FEASIBLE: "FEASIBLE",
        pywraplp.Solver.INFEASIBLE: "INFEASIBLE",
        pywraplp.Solver.UNBOUNDED: "UNBOUNDED",
    }.get(status, "NOT_SOLVED")

    base_short = np.maximum(0, D - A)
    baseline = {
        "policy": "no transfers",
        "shortage_units": float(base_short.sum()),
        "shortage_cost": float((base_short * pen).sum()),
        "transfer_cost": 0.0,
        "service_level": 1 - float(base_short.sum()) / max(total_D, 1e-9),
    }
    baseline["total_cost"] = baseline["shortage_cost"]
    greedy = _greedy(st, D, A, S, pen, H, closed)

    model_info = {
        "variables": solver.NumVariables(),
        "constraints": solver.NumConstraints(),
        "solver": "GLOP (LP)",
        "objective": "minimize transfer cost + lost-sale penalty x shortage",
        "constraint_families": [
            "supply: transfers out <= surplus above demand + safety stock",
            "shortage: unmet = demand - available - transfers in",
            "capacity: net inflow <= free capacity per warehouse",
            *(
                ["service: total shortage <= (1 - SL) x demand"]
                if params.min_service_level is not None
                else []
            ),
            *(["budget: transfer cost <= budget"] if params.transfer_budget else []),
        ],
    }
    result: dict[str, Any] = {
        "status": status_name,
        "horizon_days": H,
        "model": model_info,
        "baseline": baseline,
        "greedy_baseline": greedy,
        "scenario_notes": st.notes,
        "solve_ms": round((time.perf_counter() - t0) * 1000, 1),
    }
    if status_name not in ("OPTIMAL", "FEASIBLE"):
        if params.min_service_level is not None:
            relaxed = solve(params.model_copy(update={"min_service_level": None}), st)
            result["diagnosis"] = (
                f"No plan reaches a {params.min_service_level:.1%} fill rate under the current "
                f"constraints; the best achievable without the hard target is "
                f"{relaxed['optimized']['service_level']:.1%}."
            )
            result["best_achievable_service_level"] = relaxed["optimized"]["service_level"]
        return result

    transfers = []
    for k, var in x.items():
        v = var.solution_value()
        if v > 0.5:
            i, j, p = k
            transfers.append(
                {
                    "from": st.w_ids[i],
                    "to": st.w_ids[j],
                    "product_id": st.p_ids[p],
                    "units": round(v, 1),
                    "unit_cost": round(float(cost[k]), 3),
                    "cost": round(float(v * cost[k]), 2),
                    "transit_days": float(st.lane_days[i, j]),
                    "shortage_avoided_value": round(v * float(pen[p]), 2),
                }
            )
    transfers.sort(key=lambda t: -t["shortage_avoided_value"])
    short_units = sum(var.solution_value() for var in s.values())
    t_cost = sum(t["cost"] for t in transfers)
    opt = {
        "transfer_cost": round(t_cost, 2),
        "shortage_units": round(short_units, 1),
        "shortage_cost": round(sum(float(pen[p]) * s[j, p].solution_value() for (j, p) in s), 2),
        "service_level": 1 - short_units / max(total_D, 1e-9),
        "n_transfers": len(transfers),
    }
    opt["total_cost"] = round(opt["transfer_cost"] + opt["shortage_cost"], 2)
    duals = {k: round(c.dual_value(), 4) for k, c in cons.items() if abs(c.dual_value()) > 1e-9}
    result.update(
        objective=round(solver.Objective().Value(), 2),
        optimized=opt,
        transfers=transfers[:200],
        savings_vs_baseline=round(baseline["total_cost"] - opt["total_cost"], 2),
        savings_vs_greedy=round(greedy["total_cost"] - opt["total_cost"], 2),
        shadow_prices=duals,
        tradeoffs=_tradeoffs(opt, baseline, duals),
    )
    return result


def _greedy(st, D, A, S, pen, H, closed) -> dict[str, Any]:
    """Heuristic baseline: fill the most valuable shortages from the nearest site with surplus."""
    S = S.copy()
    need = np.maximum(0, D - A)
    t_cost = 0.0
    order = sorted(
        ((need[j, p] * pen[p], j, p) for j in range(D.shape[0]) for p in range(D.shape[1]) if need[j, p] > 0),
        reverse=True,
    )
    for _, j, p in order:
        donors = sorted(
            (st.lane_days[i, j], i)
            for i in range(D.shape[0])
            if i != j and i not in closed and S[i, p] > 0 and st.lane_days[i, j] <= H / 2
        )
        for _, i in donors:
            if need[j, p] <= 0:
                break
            u = min(S[i, p], need[j, p])
            S[i, p] -= u
            need[j, p] -= u
            t_cost += u * (st.lane_cost[i, j] * st.weight[p] + HANDLING_PER_UNIT)
    sc = float((need * pen).sum())
    return {
        "policy": "greedy nearest-surplus",
        "transfer_cost": round(t_cost, 2),
        "shortage_cost": round(sc, 2),
        "total_cost": round(t_cost + sc, 2),
        "service_level": 1 - float(need.sum()) / max(float(D.sum()), 1e-9),
    }


def _tradeoffs(opt, base, duals) -> list[str]:
    out = [
        f"Spending {opt['transfer_cost']:,.0f} on transfers avoids "
        f"{base['shortage_cost'] - opt['shortage_cost']:,.0f} of lost-sale penalty."
    ]
    if opt["shortage_units"] > 0:
        out.append(
            f"{opt['shortage_units']:,.0f} units of shortage remain: no warehouse has surplus of those "
            "products within reach, or moving them costs more than the lost sale."
        )
    for k, v in duals.items():
        if k.startswith("capacity"):
            out.append(
                f"{k.split(':')[1]} capacity is binding: one more unit of space is worth {abs(v):.2f}."
            )
        if k == "service_level":
            out.append(
                f"The hard service-level target is binding (shadow price {abs(v):.2f} per unit of shortage)."
            )
    return out
