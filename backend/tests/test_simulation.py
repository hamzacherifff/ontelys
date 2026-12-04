"""Monte Carlo: reproducibility, common random numbers and directional sanity."""

import pytest

from ontelys.optimization.state import Scenario
from ontelys.simulation.engine import SimulationParams, compare, simulate


@pytest.fixture(scope="module")
def supplier(world):
    from ontelys.core.analytics import q

    return q(
        "SELECT supplier_id, COUNT(*) n FROM supplier_products WHERE is_primary GROUP BY supplier_id "
        "ORDER BY n DESC LIMIT 1"
    ).iloc[0]["supplier_id"]


def test_same_seed_is_reproducible(world):
    p = SimulationParams(n_runs=60, seed=11)
    a, b = simulate(p), simulate(p)
    assert a["metrics"] == b["metrics"]


def test_different_seed_differs(world):
    a = simulate(SimulationParams(n_runs=60, seed=1))
    b = simulate(SimulationParams(n_runs=60, seed=2))
    assert a["metrics"]["total_cost"]["mean"] != b["metrics"]["total_cost"]["mean"]


def test_empty_scenario_has_zero_paired_impact(world):
    r = compare(SimulationParams(n_runs=60, seed=3), mitigate=False)
    assert abs(r["impact"]["delta_total_cost"]["mean"]) < 1e-6
    assert abs(r["impact"]["delta_lost_revenue"]["std"]) < 1e-6


def test_supplier_failure_does_not_improve_service(world, supplier):
    sc = Scenario(name="t", failed_suppliers=[supplier], failure_days=60)
    r = compare(
        SimulationParams(scenario=sc, n_runs=80, seed=5, horizon_days=42, dual_sourcing=False), mitigate=False
    )
    assert (
        r["scenario"]["metrics"]["fill_rate"]["mean"] <= r["baseline"]["metrics"]["fill_rate"]["mean"] + 1e-9
    )
    assert r["impact"]["delta_lost_revenue"]["mean"] >= 0


def test_demand_spike_increases_lost_revenue(world):
    sc = Scenario(name="spike", demand_multiplier=2.0)
    r = compare(SimulationParams(scenario=sc, n_runs=60, seed=8), mitigate=False)
    assert r["impact"]["delta_lost_revenue"]["mean"] > 0


def test_statistics_are_well_formed(world):
    r = simulate(SimulationParams(n_runs=100, seed=4))
    d = r["metrics"]["total_cost"]
    assert d["p5"] <= d["p50"] <= d["p95"]
    lo, hi = d["mean_ci95"]
    assert lo <= d["mean"] <= hi
    assert sum(r["histogram"]["counts"]) == 100
    f = r["metrics"]["fill_rate"]
    assert 0 <= f["p5"] <= f["p95"] <= 1


def test_mitigation_reports_probability(world, supplier):
    sc = Scenario(name="m", failed_suppliers=[supplier], failure_days=28)
    r = compare(SimulationParams(scenario=sc, n_runs=60, seed=9), mitigate=True)
    m = r["mitigation"]
    assert 0 <= m["probability_mitigation_helps"] <= 1
    assert m["n_transfers"] == len(m["transfers"])
