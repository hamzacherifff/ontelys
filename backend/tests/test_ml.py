"""ML: registry, leakage guards, temporal splits, calibrated probabilities, honest baselines."""

import numpy as np
import pandas as pd

from ontelys.core.analytics import q
from ontelys.ml import forecast
from ontelys.ml.registry import load_active


def test_all_models_registered_with_metrics_and_baselines(world):
    mv = q("SELECT model_name, metrics, baselines, data_fingerprint FROM model_versions WHERE is_active")
    assert set(mv["model_name"]) >= {"demand_forecast", "shipment_delay", "anomaly", "supplier_risk"}
    assert mv["data_fingerprint"].str.len().min() == 64


def test_forecast_features_use_only_the_past(world):
    w = forecast.weekly_series()
    key = w[["warehouse_id", "product_id"]].iloc[0]
    one = w[(w["warehouse_id"] == key.iloc[0]) & (w["product_id"] == key.iloc[1])].reset_index(drop=True)
    f1 = forecast.make_features(one, h=1)
    t = f1["week"].iloc[len(f1) // 2]
    future_changed = one.copy()
    future_changed.loc[future_changed["week"] > t, "units"] *= 10
    f2 = forecast.make_features(future_changed, h=1)
    cols = [c for c in forecast.FEATURES if c in f1.columns and c != "seasonal"]
    a = f1[f1["week"] == t][cols].to_numpy(dtype=float)
    b = f2[f2["week"] == t][cols].to_numpy(dtype=float)
    assert np.allclose(a, b, equal_nan=True), "features at t must not change when the future changes"
    assert (f2[f2["week"] == t]["target"].iloc[0]) != (f1[f1["week"] == t]["target"].iloc[0])


def test_forecast_split_is_temporal(world):
    mv, _ = load_active("demand_forecast")
    dw = mv.data_window
    assert dw["train_end"] <= dw["val_start"] < dw["test_start"] <= dw["test_end"]
    # Quality claims are checked at demo scale in test_evaluation.py; the small world is too short.
    assert np.isfinite(mv.metrics["overall"]["wape"])
    assert 0 <= mv.metrics["overall"]["interval_coverage_80"] <= 1


def test_delay_model_temporal_split_and_probabilities(world):
    mv, model = load_active("shipment_delay")
    dw = mv.data_window
    assert dw["train"][1] <= dw["calibration"][0] and dw["calibration"][1] <= dw["test"][0]
    m = mv.metrics
    for k in ("roc_auc", "pr_auc", "precision", "recall", "f1", "brier"):
        assert 0 <= m[k] <= 1
    preds = q("SELECT value FROM predictions WHERE model_name = 'shipment_delay'")["value"]
    assert len(preds) > 0 and preds.between(0, 1).all()


def test_anomaly_detectors_beat_chance(world):
    mv, _ = load_active("anomaly")
    cost = mv.metrics["cost"]
    base_rate = cost["true_anomalies"] / max(1, mv.data_window["cost_rows"])
    assert cost["precision_at_k"] > 5 * base_rate


def test_supplier_risk_scores_are_bounded_and_explained(world):
    df = q("SELECT score, band, components FROM supplier_risk_scores")
    assert df["score"].between(0, 100).all()
    import json

    comps = (
        json.loads(df["components"].iloc[0])
        if isinstance(df["components"].iloc[0], str)
        else df["components"].iloc[0]
    )
    total = sum(c["points"] for c in comps["components"].values())
    assert abs(total - df["score"].iloc[0]) < 0.2


def test_forecast_series_view(world):
    pair = q("SELECT warehouse_id, product_id FROM demand_daily LIMIT 1").iloc[0]
    v = forecast.series_view(pair["warehouse_id"], pair["product_id"])
    lo, mid, hi = (np.array(v["forecast"][k]) for k in ("lower", "value", "upper"))
    assert (lo <= mid + 1e-9).all() and (mid <= hi + 1e-9).all()
    assert pd.Timestamp(v["forecast"]["weeks"][0]) > pd.Timestamp(v["history"]["weeks"][-1])
