"""Monte Carlo what-if simulation of the supply network over a short horizon.

Model (per run, per warehouse x product, daily time step, vectorised over runs with numpy)
-----------------------------------------------------------------------------------------
* **Demand**: Gamma-Poisson (negative binomial). Each run draws a series-level demand rate
  ``lambda = mu * G`` with ``G ~ Gamma(k, 1/k)`` (forecast uncertainty, k set from the forecast
  interval width), then daily demand ``~ Poisson(lambda)``.
* **Inbound shipments** (already in the network): arrive at the planned day plus a delay drawn from
  ``Bernoulli(p_late) * (1.5 + Gamma(2, 2))`` where ``p_late`` is the calibrated ML probability.
  Planned (not yet departed) shipments from a failed supplier are cancelled.
* **Replenishment**: an (s, Q) policy re-orders when the inventory position falls below the reorder
  point. The order goes to the primary supplier; if it is failed during the outage, to an alternative
  supplier when one exists (``dual_sourcing``) with a +5 day lead-time penalty, else no order.
* **Closures**: a closed warehouse cannot serve demand (lost sales) during the closure.
* **Costs**: lost margin + goodwill on unmet demand, holding cost on stock, freight on new orders.

Statistics reported
-------------------
* Outcome distribution across runs: mean, std, P5/P50/P95. The P5-P95 band is the range of outcomes
  the model considers plausible (a 90% *prediction* interval under the model's assumptions).
* 95% *confidence* interval of the **mean** cost (CLT: mean +- 1.96 * sd / sqrt(N)): Monte Carlo
  precision of the expected value, which shrinks as N grows. The two must not be confused.
* Scenario vs baseline uses **common random numbers** (same seed, same random draws), so the paired
  difference has far lower variance than comparing two independent simulations.

Reproducibility: identical (scenario, seed, n_runs, horizon) -> identical results (tested).
"""

from __future__ import annotations

import time
from typing import Any

import numpy as np
from pydantic import BaseModel, Field

from ontelys.optimization.state import PlanningState, Scenario, load_state

GOODWILL_FRACTION = 0.25
ALT_LEAD_PENALTY = 5.0
_BLOCK = 50  # runs per block in the demand transform (memory bound, results unchanged)


class SimulationParams(BaseModel):
    scenario: Scenario = Field(default_factory=Scenario)
    horizon_days: int = Field(28, ge=7, le=90)
    n_runs: int = Field(400, ge=50, le=3000)
    seed: int = Field(2026, ge=0)
    dual_sourcing: bool = True
    transfers: list[dict] | None = None  # mitigation plan from the redistribution optimiser


def _primary_lane(st: PlanningState) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Per (w, p): primary supplier idx, lead days, freight per unit, alt lead days (nan if none), alt supplier idx."""
    W, P = st.on_hand.shape
    s_ids = st.suppliers["id"].tolist()
    prim = np.full((W, P), -1)
    lead = np.full((W, P), 30.0)
    freight = np.zeros((W, P))
    alt_lead = np.full((W, P), np.nan)
    alt_sup = np.full((W, P), -1)
    src = st.sourcing
    wi = {w: i for i, w in enumerate(st.w_ids)}
    pj = {p: j for j, p in enumerate(st.p_ids)}
    for (p, w), g in src.groupby(["product_id", "warehouse_id"]):
        if p not in pj or w not in wi:
            continue
        i, j = wi[w], pj[p]
        g = g.sort_values("is_primary", ascending=False)
        r = g.iloc[0]
        prim[i, j] = s_ids.index(r["supplier_id"])
        lead[i, j] = r["transit_days"] + 4
        freight[i, j] = r["cost_per_unit"] * st.weight[j]
        if len(g) > 1:
            a = g.iloc[1:].sort_values("transit_days").iloc[0]
            alt_sup[i, j] = s_ids.index(a["supplier_id"])
            alt_lead[i, j] = a["transit_days"] + 4 + ALT_LEAD_PENALTY
    return prim, lead, freight, alt_lead, alt_sup


def simulate(params: SimulationParams, st: PlanningState | None = None) -> dict[str, Any]:
    st = st or load_state(params.scenario)
    sc = params.scenario
    N, H = params.n_runs, params.horizon_days
    W, P = st.on_hand.shape
    rng = np.random.default_rng(params.seed)  # one stream, fixed draw order => common random numbers

    # demand: Gamma-Poisson. k from forecast CV (sd/mu), bounded for stability
    mu = np.maximum(st.daily_mu, 1e-6)
    cv = np.clip(st.daily_sd / mu / np.sqrt(7), 0.05, 1.0)  # weekly-level relative uncertainty
    k = 1 / cv**2
    G = rng.gamma(k[None], 1 / k[None], size=(N, W, P))
    U_dem = rng.random((N, H, W, P))  # uniforms -> Poisson via inverse transform for CRN stability
    # elementwise transform, done in blocks of runs (and in place) to bound peak memory
    demand = U_dem
    for a in range(0, N, _BLOCK):
        demand[a : a + _BLOCK] = _poisson_inv(mu[None, None] * G[a : a + _BLOCK, None], U_dem[a : a + _BLOCK])
    del U_dem  # (N, H, W, P) demand now lives in the same buffer

    # inbound pipeline
    wi = {w: i for i, w in enumerate(st.w_ids)}
    pj = {p: j for j, p in enumerate(st.p_ids)}
    s_ids = st.suppliers["id"].tolist()
    failed = np.array([s in sc.failed_suppliers for s in s_ids])
    inb = st.inbound.reset_index(drop=True)
    n_in = len(inb)
    U_late = rng.random((N, max(n_in, 1)))
    D_late = 1.5 + rng.gamma(2.0, 2.0, size=(N, max(n_in, 1)))
    arrivals = np.zeros((N, H + 1, W, P))
    for idx, r in enumerate(inb.itertuples(index=False)):
        if r.cancelled or r.destination_id not in wi or r.product_id not in pj:
            continue
        day = np.full(N, float(r.day))
        day += np.where(U_late[:, idx] < r.p_late, D_late[:, idx], 0.0)
        d = np.clip(np.round(day).astype(int), 0, H)  # day H bucket = arrives after horizon (ignored)
        np.add.at(arrivals, (np.arange(N), d, wi[r.destination_id], pj[r.product_id]), r.quantity)
    arrivals[:, H] = 0

    # mitigation transfers (deterministic lanes): leave origin at t=0, arrive after lane transit
    if params.transfers:
        for t in params.transfers:
            i, j, p = wi.get(t["from"]), wi.get(t["to"]), pj.get(t["product_id"])
            if None in (i, j, p):
                continue
            day = int(np.ceil(t.get("transit_days", st.lane_days[i, j])))
            arrivals[:, 0, i, p] -= t["units"]
            if day < H:
                arrivals[:, day, j, p] += t["units"]

    prim, lead, freight, alt_lead, alt_sup = _primary_lane(st)
    order_q = np.maximum(np.ceil(st.daily_mu * 21), 1)
    closed = np.zeros((H, W), dtype=bool)
    for w in sc.closed_warehouses:
        if w in wi:
            closed[: sc.closure_days, wi[w]] = True

    inv = np.repeat(st.on_hand[None], N, axis=0).astype(float)
    pipeline_pos = np.zeros((N, W, P))  # units on order not yet arrived (new orders only)
    for r in inb.itertuples(index=False):
        if not r.cancelled and r.destination_id in wi and r.product_id in pj:
            pipeline_pos[:, wi[r.destination_id], pj[r.product_id]] += r.quantity
    # one arrivals ledger: scheduled inbound + mitigation transfers, then new orders (bucket H = after
    # the horizon). Quantities are whole units, so merging the ledgers does not change any sum.
    future = arrivals
    del arrivals
    late_rate = 0.3
    on_time = rng.random((N, H, W, P)) >= late_rate  # boolean right away: 1 byte per cell
    extra_delay = rng.gamma(2.0, 2.0, size=(N, H, W, P))  # same draw order as before
    extra_delay += 1.5
    extra_delay[on_time] = 0.0  # the delay applies only to late orders
    del on_time
    lost = np.zeros((N, W, P))
    served = np.zeros((N, W, P))
    holding = np.zeros(N)
    freight_cost = np.zeros(N)
    stockout_days = np.zeros((N, W, P))
    for t in range(H):
        inv += future[:, t]
        pipeline_pos -= future[:, t]
        inv = np.maximum(inv, 0)
        dem = demand[:, t]
        can = np.where(closed[t][None, :, None], 0.0, inv)
        s_ = np.minimum(can, dem)
        served += s_
        lost += dem - s_
        stockout_days += dem > s_
        inv -= s_
        holding += (inv * st.holding[None, :, None]).sum(axis=(1, 2))
        # replenishment decisions
        position = inv + np.maximum(pipeline_pos, 0)
        need = position < st.reorder_point[None]
        prim_failed = (prim >= 0) & failed[np.clip(prim, 0, None)] & (t < sc.failure_days)
        use_alt = prim_failed & params.dual_sourcing & ~np.isnan(alt_lead)
        alt_ok = use_alt & ~failed[np.clip(alt_sup, 0, None)]
        can_order = (prim >= 0) & (~prim_failed | alt_ok)
        place = need & can_order[None]
        if place.any():
            lt = np.where(alt_ok, alt_lead, lead)[None] + sc.transport_delay_days
            lt = lt + extra_delay[:, t]
            arr_day = np.clip(t + np.round(lt).astype(int), t + 1, H)
            n_idx, w_idx, p_idx = np.nonzero(place)
            qty = order_q[w_idx, p_idx]
            np.add.at(future, (n_idx, arr_day[n_idx, w_idx, p_idx], w_idx, p_idx), qty)
            np.add.at(pipeline_pos, (n_idx, w_idx, p_idx), qty)
            # freight accrues when goods arrive inside the horizon (charging at order time would
            # penalise ordering for deliveries whose benefit falls outside the horizon)
            inside = arr_day[n_idx, w_idx, p_idx] < H
            np.add.at(
                freight_cost,
                n_idx[inside],
                qty[inside] * freight[w_idx[inside], p_idx[inside]] * sc.transport_cost_multiplier,
            )

    margin = (st.price - st.unit_cost)[None, None]
    pen = margin + GOODWILL_FRACTION * st.price[None, None]
    lost_revenue = (lost * st.price[None, None]).sum(axis=(1, 2))
    lost_cost = (lost * pen).sum(axis=(1, 2))
    total_cost = lost_cost + holding + freight_cost
    total_dem = demand.sum(axis=(1, 2, 3))
    fill = 1 - lost.sum(axis=(1, 2)) / np.maximum(total_dem, 1)
    p_stockout = (lost > 0).mean(axis=0)  # (W, P) probability of any stockout in the horizon

    exp_lost_rev = (lost * st.price[None, None]).mean(axis=0)
    affected = []
    for i in range(W):
        for j in range(P):
            if p_stockout[i, j] >= 0.2:
                affected.append(
                    {
                        "warehouse_id": st.w_ids[i],
                        "product_id": st.p_ids[j],
                        "p_stockout": round(float(p_stockout[i, j]), 3),
                        "expected_lost_units": round(float(lost[:, i, j].mean()), 1),
                        "expected_lost_revenue": round(float(exp_lost_rev[i, j]), 2),
                        "expected_stockout_days": round(float(stockout_days[:, i, j].mean()), 1),
                    }
                )
    affected.sort(key=lambda a: -a["expected_lost_revenue"])
    by_wh = [
        {
            "warehouse_id": st.w_ids[i],
            "expected_lost_revenue": round(float(exp_lost_rev[i].sum()), 2),
            "fill_rate": round(float(1 - lost[:, i].sum() / max(demand[:, :, i].sum(), 1)), 4),
        }
        for i in range(W)
    ]
    return {
        "scenario": sc.model_dump(),
        "scenario_notes": st.notes,
        "n_runs": N,
        "horizon_days": H,
        "seed": params.seed,
        "dual_sourcing": params.dual_sourcing,
        "metrics": {
            "total_cost": _dist(total_cost),
            "lost_revenue": _dist(lost_revenue),
            "fill_rate": _dist(fill),
            "holding_cost": _dist(holding),
            "freight_cost": _dist(freight_cost),
        },
        "histogram": _hist(total_cost),
        "affected": affected[:40],
        "by_warehouse": by_wh,
        "_samples": {"total_cost": total_cost, "lost_revenue": lost_revenue, "fill": fill},
    }


def _poisson_inv(lam: np.ndarray, u: np.ndarray) -> np.ndarray:
    """Poisson quantile function via normal approximation with continuity correction for large lambda
    and exact inversion through the CDF recursion for small lambda (vectorised, CRN-friendly)."""
    lam = np.broadcast_to(lam, u.shape)
    out = np.empty(u.shape)
    small = lam < 30
    if small.any():
        ls, us = lam[small], u[small]
        k = np.zeros_like(ls)
        p = np.exp(-ls)
        c = p.copy()
        for n in range(1, 80):
            more = us > c
            if not more.any():
                break
            k = np.where(more, k + 1, k)
            p = p * ls / n
            c = c + p
        out[small] = k
    if (~small).any():
        from scipy.special import ndtri

        lb, ub = lam[~small], np.clip(u[~small], 1e-9, 1 - 1e-9)
        out[~small] = np.maximum(0, np.round(lb + np.sqrt(lb) * ndtri(ub)))
    return out


def _dist(x: np.ndarray) -> dict[str, float]:
    n = len(x)
    m, sd = float(np.mean(x)), float(np.std(x, ddof=1))
    half = 1.96 * sd / np.sqrt(n)
    return {
        "mean": m,
        "std": sd,
        "p5": float(np.percentile(x, 5)),
        "p50": float(np.percentile(x, 50)),
        "p95": float(np.percentile(x, 95)),
        "mean_ci95": [float(m - half), float(m + half)],
    }


def _hist(x: np.ndarray, bins: int = 30) -> dict[str, list[float]]:
    c, e = np.histogram(x, bins=bins)
    return {"counts": c.tolist(), "edges": [round(float(v), 2) for v in e]}


def compare(params: SimulationParams, mitigate: bool = True) -> dict[str, Any]:
    """Scenario vs baseline (and optionally vs scenario + optimised mitigation), paired via CRN."""
    from ontelys.optimization.redistribution import RedistributionParams
    from ontelys.optimization.redistribution import solve as solve_redistribution

    t0 = time.perf_counter()
    base_params = params.model_copy(update={"scenario": Scenario(name="baseline")})
    base = simulate(base_params)
    scen = simulate(params)
    out: dict[str, Any] = {"baseline": _public(base), "scenario": _public(scen)}
    d = scen["_samples"]["total_cost"] - base["_samples"]["total_cost"]
    out["impact"] = {
        "delta_total_cost": _dist(d),
        "delta_lost_revenue": _dist(scen["_samples"]["lost_revenue"] - base["_samples"]["lost_revenue"]),
        "interpretation": "Paired difference (common random numbers). mean_ci95 is the Monte Carlo "
        "confidence interval of the expected impact; p5-p95 is the spread of "
        "plausible outcomes under the model's assumptions.",
    }
    if mitigate:
        plan = solve_redistribution(
            RedistributionParams(horizon_days=min(params.horizon_days, 21), scenario=params.scenario)
        )
        transfers = plan.get("transfers", []) if plan["status"] == "OPTIMAL" else []
        mit = simulate(params.model_copy(update={"transfers": transfers}))
        dm = mit["_samples"]["total_cost"] - scen["_samples"]["total_cost"]
        out["mitigated"] = _public(mit)
        out["mitigation"] = {
            "plan_status": plan["status"],
            "n_transfers": len(transfers),
            "transfer_cost": plan.get("optimized", {}).get("transfer_cost", 0.0),
            "transfers": transfers,
            "delta_vs_unmitigated": _dist(dm),
            "probability_mitigation_helps": float((dm < 0).mean()),
        }
    out["recommendations"] = _recommend(params.scenario, out)
    out["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    return out


def _public(r: dict) -> dict:
    return {k: v for k, v in r.items() if not k.startswith("_")}


def _recommend(sc: Scenario, out: dict) -> list[dict[str, Any]]:
    from ontelys.ontology.service import dependency_summary

    recs = []
    if "mitigation" in out and out["mitigation"]["n_transfers"]:
        m = out["mitigation"]
        saved = -m["delta_vs_unmitigated"]["mean"]
        recs.append(
            {
                "action": "rebalance_inventory",
                "priority": "high" if saved > 0 else "low",
                "text": f"Execute {m['n_transfers']} inventory transfers (cost {m['transfer_cost']:,.0f}); "
                f"expected net cost change {-saved:+,.0f} "
                f"(95% CI {m['delta_vs_unmitigated']['mean_ci95'][0]:+,.0f} to "
                f"{m['delta_vs_unmitigated']['mean_ci95'][1]:+,.0f}), helps in "
                f"{m['probability_mitigation_helps']:.0%} of runs.",
            }
        )
    if sc.failed_suppliers:
        dep = dependency_summary()
        sole = [
            p
            for p in dep["single_sourced_products"]
            if p in {a["product_id"] for a in out["scenario"]["affected"]}
        ]
        recs.append(
            {
                "action": "reallocate_sourcing",
                "priority": "high",
                "text": f"Shift open demand from {', '.join(sc.failed_suppliers)} to alternative suppliers "
                "(run the supplier-allocation optimiser with this scenario).",
            }
        )
        if sole:
            recs.append(
                {
                    "action": "qualify_alternative_supplier",
                    "priority": "medium",
                    "text": f"Products {', '.join(sole[:6])} are single-sourced and stock out in this scenario: "
                    "qualify a second source.",
                }
            )
    top = out["scenario"]["affected"][:3]
    if top:
        recs.append(
            {
                "action": "expedite",
                "priority": "medium",
                "text": "Highest-exposure positions: "
                + "; ".join(
                    f"{a['product_id']}@{a['warehouse_id']} (P(stockout)={a['p_stockout']:.0%})" for a in top
                )
                + ". Consider expediting inbound shipments for these.",
            }
        )
    return recs
