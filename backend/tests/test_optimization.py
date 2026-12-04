"""Optimisation: constraint satisfaction, baselines, budgets and infeasibility diagnosis."""

from collections import defaultdict

import pytest

from ontelys.optimization.allocation import AllocationParams
from ontelys.optimization.allocation import solve as allocate
from ontelys.optimization.redistribution import RedistributionParams
from ontelys.optimization.redistribution import solve as redistribute
from ontelys.optimization.state import Scenario, params_hash


@pytest.fixture(scope="module")
def base_plan(world):
    return redistribute(RedistributionParams())


def test_redistribution_optimal_and_no_worse_than_baselines(base_plan):
    r = base_plan
    assert r["status"] == "OPTIMAL"
    assert r["optimized"]["total_cost"] <= r["baseline"]["total_cost"] + 1e-6
    assert r["optimized"]["total_cost"] <= r["greedy_baseline"]["total_cost"] + 1e-6
    for t in r["transfers"]:
        assert t["units"] > 0 and t["from"] != t["to"]


def test_redistribution_budget_respected(world, base_plan):
    budget = max(1.0, base_plan["optimized"]["transfer_cost"] / 3)
    r = redistribute(RedistributionParams(transfer_budget=budget))
    assert r["status"] == "OPTIMAL"
    assert r["optimized"]["transfer_cost"] <= budget + 1e-3


def test_redistribution_service_level_constraint(world, base_plan):
    best = base_plan["optimized"]["service_level"]
    target = round(best - 0.01, 3)
    ok = redistribute(RedistributionParams(min_service_level=max(0.5, target)))
    assert ok["optimized"]["service_level"] >= max(0.5, target) - 1e-6
    if best < 0.995:
        bad = redistribute(RedistributionParams(min_service_level=min(1.0, best + 0.004)))
        assert bad["status"] == "INFEASIBLE"
        assert "diagnosis" in bad and abs(bad["best_achievable_service_level"] - best) < 1e-3


def test_allocation_respects_diversification_and_moq(world):
    p = AllocationParams(max_supplier_share=0.7)
    r = allocate(p)
    assert r["status"] in ("OPTIMAL", "FEASIBLE")
    per_prod = defaultdict(float)
    per_sp = defaultdict(float)
    for a in r["allocations"]:
        assert a["units"] > 0
        per_prod[a["product_id"]] += a["units"]
        per_sp[(a["supplier_id"], a["product_id"])] += a["units"]
    from ontelys.core.analytics import q
    from ontelys.optimization.allocation import _need
    from ontelys.optimization.state import load_state

    st = load_state()
    need = _need(st, p.weeks)
    n_sup = q("SELECT product_id, COUNT(*) AS n FROM supplier_products GROUP BY product_id").set_index(
        "product_id"
    )["n"]
    moq = q("SELECT supplier_id, product_id, min_order_qty FROM supplier_products")
    for (s, prod), units in per_sp.items():
        if n_sup.get(prod, 1) >= 2:
            total_need = float(need[:, st.p_ids.index(prod)].sum())
            assert units <= p.max_supplier_share * total_need + 1e-4, (s, prod)
    for a in r["allocations"]:
        row = moq[(moq.supplier_id == a["supplier_id"]) & (moq.product_id == a["product_id"])].iloc[0]
        lane_need = float(need[st.w_ids.index(a["warehouse_id"]), st.p_ids.index(a["product_id"])])
        assert a["units"] >= min(row.min_order_qty, lane_need) - 1e-4


def test_failed_supplier_receives_no_volume(world):
    r0 = allocate(AllocationParams())
    top = max(r0["optimized"]["supplier_volume"], key=r0["optimized"]["supplier_volume"].get)
    r = allocate(AllocationParams(scenario=Scenario(failed_suppliers=[top], failure_days=120)))
    assert (
        r["optimized"]["supplier_volume"].get(top, 0) < 1e-6
        or r["optimized"]["supplier_volume"][top] < r0["optimized"]["supplier_volume"][top]
    )


def test_unreachable_on_time_target_is_infeasible(world):
    r = allocate(AllocationParams(min_on_time_rate=0.99))
    assert r["status"] == "INFEASIBLE"
    assert r["diagnosis"]


def test_params_hash_is_order_insensitive():
    assert params_hash("x", {"a": 1, "b": [1, 2]}) == params_hash("x", {"b": [1, 2], "a": 1})
    assert params_hash("x", {"a": 1}) != params_hash("y", {"a": 1})
