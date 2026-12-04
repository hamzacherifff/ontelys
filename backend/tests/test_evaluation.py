"""Out-of-sample re-check of the headline model claims (slow: full demo-scale world, ~2-3 min).

The documented metrics were obtained on seed 42. Some feature choices (anomaly features, delay-model
grid) were revised after looking at seed-42 results, so the honest check is a *different* seed that
was never used during development. Run with: ``pytest -m slow``.
"""

import os

import pytest

pytestmark = pytest.mark.slow


@pytest.fixture(scope="module")
def demo_world(tmp_path_factory):
    import subprocess
    import sys

    root = tmp_path_factory.mktemp("eval")
    env = {
        **os.environ,
        "ONTELYS_DATABASE_URL": f"sqlite:///{(root / 'eval.db').as_posix()}",
        "ONTELYS_DATA_DIR": str(root / "raw"),
        "ONTELYS_ARTIFACTS_DIR": str(root / "artifacts"),
        "ONTELYS_DATASET_SCALE": "demo",
        "ONTELYS_SEED": "7",
    }
    # Separate process: the session-scoped test world keeps its own cached engine/settings.
    subprocess.run(
        [sys.executable, "-m", "ontelys.cli", "bootstrap", "--regenerate"],
        env=env,
        check=True,
        capture_output=True,
    )
    code = (
        "import json; from ontelys.core.analytics import q;"
        "df=q('SELECT model_name, metrics, baselines FROM model_versions WHERE is_active');"
        "print(json.dumps({r.model_name: {'m': json.loads(r.metrics) if isinstance(r.metrics,str) else r.metrics,"
        "'b': json.loads(r.baselines) if isinstance(r.baselines,str) else r.baselines} for r in df.itertuples()}))"
    )
    out = subprocess.run([sys.executable, "-c", code], env=env, check=True, capture_output=True, text=True)
    import json

    return json.loads(out.stdout.strip().splitlines()[-1])


def test_forecast_beats_all_naive_baselines(demo_world):
    m, b = demo_world["demand_forecast"]["m"]["overall"], demo_world["demand_forecast"]["b"]["overall"]
    assert m["wape"] < min(b["naive"]["wape"], b["seasonal_naive"]["wape"], b["moving_avg_4"]["wape"])
    assert 0.72 <= m["interval_coverage_80"] <= 0.88


def test_delay_model_is_informative_and_calibrated(demo_world):
    m, b = demo_world["shipment_delay"]["m"], demo_world["shipment_delay"]["b"]
    assert m["roc_auc"] > 0.62
    assert m["pr_auc"] > b["prevalence"]["pr_auc"]
    assert m["brier"] < m["base_rate"] * (1 - m["base_rate"])  # better than predicting the base rate


def test_cost_anomaly_detector_is_precise(demo_world):
    assert demo_world["anomaly"]["m"]["cost"]["precision_at_k"] > 0.8
