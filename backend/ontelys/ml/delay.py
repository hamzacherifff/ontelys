"""Shipment delay prediction: calibrated probability that a shipment arrives > 1 day late.

Leakage controls
----------------
* Features are restricted to information known at the **planned departure** date.
* Historical supplier / route reliability features are computed *point-in-time* with
  ``merge_asof``: only shipments that had **already arrived** before this shipment's departure count.
* Temporal split by departure date: train (oldest ~70%) | calibration (~15%) | test (latest ~15%).
  Training rows are further restricted to shipments whose label was observable (arrived) before the
  calibration window starts, mimicking what would have been known at training time.
* Probabilities are calibrated with isotonic regression on the calibration window; the decision
  threshold (max F1) is also chosen there, never on the test set.
"""

from __future__ import annotations

import time
from typing import Any

import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    f1_score,
    log_loss,
    precision_recall_curve,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from ontelys.core.analytics import q
from ontelys.core.db import session_scope
from ontelys.core.models import Prediction
from ontelys.ml.registry import fingerprint, load_active, register

SEED = 11
CATS = ["mode", "carrier", "origin_region", "dest_region"]
NUM = [
    "distance_km",
    "transit_days",
    "quantity",
    "load_kg",
    "month",
    "dow",
    "sup_late_rate",
    "sup_n_hist",
    "sup_late_rate_90d",
    "route_late_rate",
    "disruption_severity",
    "lead_buffer_days",
]
FEATURES = NUM + CATS
PARAMS = dict(
    objective="binary",
    learning_rate=0.03,
    num_leaves=15,
    min_data_in_leaf=40,
    feature_fraction=0.85,
    bagging_fraction=0.85,
    bagging_freq=1,
    lambda_l2=2.0,
    verbose=-1,
    seed=SEED,
)
PRIOR_N, PRIOR_RATE = 10.0, 0.3  # Beta prior for smoothed historical rates


def _point_in_time_rate(
    df: pd.DataFrame, hist: pd.DataFrame, key: str, prefix: str, window_days: int | None = None
) -> pd.DataFrame:
    """Smoothed late rate of prior *arrived* shipments for ``key`` strictly before departure."""
    h = hist.sort_values("arrived")[[key, "arrived", "late"]].copy()
    h["cum_n"] = h.groupby(key).cumcount() + 1
    h["cum_late"] = h.groupby(key)["late"].cumsum()
    left = df[[key, "dep"]].reset_index().sort_values("dep")
    m = pd.merge_asof(
        left,
        h.rename(columns={"arrived": "dep"})[[key, "dep", "cum_n", "cum_late"]],
        on="dep",
        by=key,
        allow_exact_matches=False,
        direction="backward",
    )
    if window_days:
        left2 = left.assign(dep=left["dep"] - pd.Timedelta(days=window_days))
        m2 = pd.merge_asof(
            left2,
            h.rename(columns={"arrived": "dep"})[[key, "dep", "cum_n", "cum_late"]],
            on="dep",
            by=key,
            allow_exact_matches=False,
            direction="backward",
        )
        n = m["cum_n"].fillna(0).to_numpy() - m2["cum_n"].fillna(0).to_numpy()
        late = m["cum_late"].fillna(0).to_numpy() - m2["cum_late"].fillna(0).to_numpy()
    else:
        n, late = m["cum_n"].fillna(0).to_numpy(), m["cum_late"].fillna(0).to_numpy()
    rate = (late + PRIOR_N * PRIOR_RATE) / (n + PRIOR_N)
    out = pd.DataFrame({"index": m["index"], f"{prefix}_late_rate": rate, f"{prefix}_n": n}).set_index(
        "index"
    )
    return out.sort_index()


def build_frame() -> pd.DataFrame:
    s = q(
        "SELECT s.id, s.origin_id, s.destination_id, s.route_id, s.carrier, s.mode, s.quantity, s.planned_departure, "
        "s.planned_arrival, s.actual_arrival, s.delay_days, s.status, p.weight_kg, r.distance_km, r.transit_days, "
        "su.region AS origin_region, w.region AS dest_region, po.order_date, po.promised_date "
        "FROM shipments s JOIN routes r ON r.id = s.route_id JOIN products p ON p.id = s.product_id "
        "JOIN suppliers su ON su.id = s.origin_id JOIN warehouses w ON w.id = s.destination_id "
        "LEFT JOIN purchase_orders po ON po.id = s.purchase_order_id"
    )
    for c in ("planned_departure", "planned_arrival", "actual_arrival", "order_date", "promised_date"):
        s[c] = pd.to_datetime(s[c])
    s["dep"] = s["planned_departure"]
    s["late"] = (s["delay_days"] > 1).astype(float).where(s["status"] == "delivered")
    s["load_kg"] = s["quantity"] * s["weight_kg"]
    s["month"] = s["dep"].dt.month
    s["dow"] = s["dep"].dt.dayofweek
    s["lead_buffer_days"] = (s["promised_date"] - s["dep"]).dt.days - s["transit_days"]
    hist = s[s["status"] == "delivered"].rename(columns={"actual_arrival": "arrived"})
    sup = _point_in_time_rate(s, hist, "origin_id", "sup", None)
    sup90 = _point_in_time_rate(s, hist, "origin_id", "sup90", 90)
    rte = _point_in_time_rate(s, hist, "route_id", "route", None)
    s["sup_late_rate"], s["sup_n_hist"] = sup["sup_late_rate"], sup["sup_n"]
    s["sup_late_rate_90d"] = sup90["sup90_late_rate"]
    s["route_late_rate"] = rte["route_late_rate"]
    # disruptions active at departure that affect this supplier or its region (known in real time)
    d = q("SELECT region, affected_entity_id, severity, start_date, end_date FROM disruptions")
    d["start_date"], d["end_date"] = pd.to_datetime(d["start_date"]), pd.to_datetime(d["end_date"])
    sev = np.zeros(len(s))
    for _, r in d.iterrows():
        hit = (s["dep"] >= r["start_date"]) & (s["dep"] <= r["end_date"])
        hit &= (
            (s["origin_id"] == r["affected_entity_id"])
            if r["affected_entity_id"]
            else (s["origin_region"] == r["region"])
        )
        sev = np.where(hit, np.maximum(sev, r["severity"]), sev)
    s["disruption_severity"] = sev
    for c in CATS:
        s[c] = s[c].astype("category")
    return s.sort_values("dep").reset_index(drop=True)


def _metrics(y: np.ndarray, p: np.ndarray, thr: float) -> dict[str, float]:
    yhat = (p >= thr).astype(int)
    return {
        "roc_auc": float(roc_auc_score(y, p)),
        "pr_auc": float(average_precision_score(y, p)),
        "precision": float(precision_score(y, yhat, zero_division=0)),
        "recall": float(recall_score(y, yhat)),
        "f1": float(f1_score(y, yhat)),
        "brier": float(brier_score_loss(y, p)),
        "log_loss": float(log_loss(y, np.clip(p, 1e-6, 1 - 1e-6))),
        "base_rate": float(y.mean()),
        "threshold": float(thr),
        "n": int(len(y)),
    }


def _calibration_curve(y: np.ndarray, p: np.ndarray, bins: int = 10) -> list[dict[str, float]]:
    edges = np.linspace(0, 1, bins + 1)
    out = []
    for lo, hi in zip(edges[:-1], edges[1:], strict=True):
        m = (p >= lo) & (p < hi if hi < 1 else p <= hi)
        if m.sum() >= 5:
            out.append(
                {
                    "bin": f"{lo:.1f}-{hi:.1f}",
                    "mean_pred": float(p[m].mean()),
                    "observed": float(y[m].mean()),
                    "n": int(m.sum()),
                }
            )
    return out


class DelayModel:
    """Picklable wrapper: LightGBM booster + isotonic calibrator + category levels."""

    def __init__(self, booster, iso, levels, threshold):
        self.booster, self.iso, self.levels, self.threshold = booster, iso, levels, threshold

    def _prep(self, df: pd.DataFrame) -> pd.DataFrame:
        X = df[FEATURES].copy()
        for c in CATS:
            X[c] = pd.Categorical(X[c].astype(str), categories=self.levels[c])
        return X

    def raw(self, df):
        return self.booster.predict(self._prep(df))

    def predict_proba(self, df):
        return self.iso.predict(self.raw(df))

    def contributions(self, df) -> np.ndarray:
        """Per-feature SHAP contributions (log-odds space) from LightGBM's TreeSHAP."""
        return self.booster.predict(self._prep(df), pred_contrib=True)


def train() -> dict[str, Any]:
    t0 = time.perf_counter()
    s = build_frame()
    lab = s[s["late"].notna()].copy()
    n = len(lab)
    c1, c2 = lab["dep"].iloc[int(n * 0.70)], lab["dep"].iloc[int(n * 0.85)]
    train_df = lab[(lab["dep"] < c1) & (lab["actual_arrival"] < c1)]  # labels observable at training time
    cal_df = lab[(lab["dep"] >= c1) & (lab["dep"] < c2)]
    test_df = lab[lab["dep"] >= c2]
    levels = {c: sorted(s[c].astype(str).unique().tolist()) for c in CATS}

    def prep(df):
        X = df[FEATURES].copy()
        for c in CATS:
            X[c] = pd.Categorical(X[c].astype(str), categories=levels[c])
        return X

    # number of rounds chosen by early stopping on the last 15% of the training window
    k = int(len(train_df) * 0.85)
    dtr = lgb.Dataset(prep(train_df.iloc[:k]), train_df["late"].iloc[:k])
    dva = lgb.Dataset(prep(train_df.iloc[k:]), train_df["late"].iloc[k:], reference=dtr)
    # small, documented grid; selection uses the inner validation slice only (never calibration/test)
    grid = [
        dict(num_leaves=nl, min_data_in_leaf=md, learning_rate=lr)
        for nl in (4, 7, 15)
        for md in (40, 120)
        for lr in (0.02, 0.05)
    ]
    search = []
    for g in grid:
        b = lgb.train(
            {**PARAMS, **g}, dtr, 3000, valid_sets=[dva], callbacks=[lgb.early_stopping(100, verbose=False)]
        )
        auc = float(
            roc_auc_score(
                train_df["late"].iloc[k:], b.predict(prep(train_df.iloc[k:]), num_iteration=b.best_iteration)
            )
        )
        search.append({**g, "val_auc": round(auc, 4), "rounds": int(b.best_iteration)})
    best = max(search, key=lambda r: r["val_auc"])
    params = {**PARAMS, **{k_: best[k_] for k_ in ("num_leaves", "min_data_in_leaf", "learning_rate")}}
    booster = lgb.train(params, lgb.Dataset(prep(train_df), train_df["late"]), max(best["rounds"], 20))

    raw_cal = booster.predict(prep(cal_df))
    iso = IsotonicRegression(out_of_bounds="clip", y_min=0.001, y_max=0.999).fit(raw_cal, cal_df["late"])
    p_cal = iso.predict(raw_cal)
    pr, rc, th = precision_recall_curve(cal_df["late"], p_cal)
    f1s = 2 * pr[:-1] * rc[:-1] / np.clip(pr[:-1] + rc[:-1], 1e-9, None)
    thr = float(th[int(np.argmax(f1s))])
    model = DelayModel(booster, iso, levels, thr)

    y = test_df["late"].to_numpy()
    p_raw = booster.predict(prep(test_df))
    p = iso.predict(p_raw)
    metrics = _metrics(y, p, thr)
    metrics["brier_uncalibrated"] = float(brier_score_loss(y, p_raw))

    # baselines: (1) supplier historical rate alone, (2) logistic regression on numeric features
    base_rate_p = test_df["sup_late_rate"].to_numpy()
    lr = make_pipeline(StandardScaler(), LogisticRegression(max_iter=2000))
    Xn = pd.get_dummies(train_df[FEATURES], columns=CATS, dtype=float)
    lr.fit(Xn, train_df["late"])
    Xt = pd.get_dummies(test_df[FEATURES], columns=CATS, dtype=float).reindex(
        columns=Xn.columns, fill_value=0
    )
    p_lr = lr.predict_proba(Xt)[:, 1]
    baselines = {
        "supplier_history_rate": {
            "roc_auc": float(roc_auc_score(y, base_rate_p)),
            "pr_auc": float(average_precision_score(y, base_rate_p)),
        },
        "logistic_regression": {
            "roc_auc": float(roc_auc_score(y, p_lr)),
            "pr_auc": float(average_precision_score(y, p_lr)),
            "brier": float(brier_score_loss(y, p_lr)),
        },
        "prevalence": {"pr_auc": float(y.mean())},
    }

    # permutation importance on the test window (drop in ROC-AUC), plus gain importance
    rng = np.random.default_rng(SEED)
    Xte = prep(test_df)
    base_auc = metrics["roc_auc"]
    perm = {}
    for f in FEATURES:
        Xp = Xte.copy()
        perm_vals = Xp[f].to_numpy()[rng.permutation(len(Xp))]
        Xp[f] = pd.Categorical(perm_vals, categories=levels[f]) if f in CATS else perm_vals
        perm[f] = round(base_auc - float(roc_auc_score(y, booster.predict(Xp))), 4)
    gain = dict(zip(FEATURES, booster.feature_importance("gain"), strict=True))
    gt = sum(gain.values()) or 1

    mv_id = register(
        "shipment_delay",
        "LightGBM binary + isotonic calibration",
        model,
        params={
            **params,
            "num_boost_round": int(best["rounds"]),
            "label": "delay_days > 1",
            "hyperparameter_search": search,
        },
        features=FEATURES,
        metrics=metrics,
        baselines=baselines,
        data_window={
            "train": [str(train_df["dep"].min().date()), str(c1.date())],
            "calibration": [str(c1.date()), str(c2.date())],
            "test": [str(c2.date()), str(test_df["dep"].max().date())],
            "n_train": len(train_df),
            "n_cal": len(cal_df),
            "n_test": len(test_df),
        },
        data_fp=fingerprint(lab[["id", "late"]]),
        seconds=time.perf_counter() - t0,
        diagnostics={
            "calibration_curve": _calibration_curve(y, p),
            "calibration_curve_uncalibrated": _calibration_curve(y, p_raw),
            "permutation_importance_auc_drop": dict(sorted(perm.items(), key=lambda x: -x[1])),
            "gain_importance": {
                k: round(float(v) / gt, 4) for k, v in sorted(gain.items(), key=lambda x: -x[1])
            },
            "confusion": _confusion(y, p, thr),
            "oracle_auc_synthetic": _oracle_auc(test_df),
        },
    )
    n_pred = predict_open(s)
    return {"model_version_id": mv_id, "test": metrics, "baselines": baselines, "predictions_written": n_pred}


def _oracle_auc(te: pd.DataFrame) -> float | None:
    """SYNTHETIC-ONLY diagnostic: ROC-AUC of the generator's true logit on the test window.

    This is the approximate ceiling any model can reach on this data (irreducible Bernoulli noise).
    It reads the evaluation-only ground truth and is skipped when that file is absent.
    """
    import json

    from ontelys.core.config import get_settings
    from ontelys.data.synthetic import AS_OF, CARRIERS, SCALES

    path = get_settings().data_dir / "_ground_truth" / "supplier_latent.json"
    if not path.exists():
        return None
    lat = json.loads(path.read_text())
    days = SCALES[get_settings().dataset_scale]["days"]
    start = pd.Timestamp(AS_OF) - pd.Timedelta(days=days - 1)
    di = (te["dep"] - start).dt.days.to_numpy()
    rel = np.array(
        [lat[o]["reliability"] + lat[o]["drift"] * d / days for o, d in zip(te["origin_id"], di, strict=True)]
    )
    peak = (
        te["dep"].dt.month.isin([11, 12])
        | ((te["origin_region"].astype(str) == "APAC") & (te["dep"].dt.month == 2))
    ).astype(float)
    z = (
        5 * (1 - rel)
        + 0.35 * (te["mode"].astype(str) == "sea")
        + 0.12 * te["distance_km"] / 5000
        + 0.7 * peak
        + 3 * te["disruption_severity"]
        + te["carrier"].astype(str).map(CARRIERS).astype(float)
    )
    return round(float(roc_auc_score(te["late"], z)), 4)


def _confusion(y, p, thr) -> dict[str, int]:
    yhat = p >= thr
    return {
        "tp": int(((y == 1) & yhat).sum()),
        "fp": int(((y == 0) & yhat).sum()),
        "fn": int(((y == 1) & ~yhat).sum()),
        "tn": int(((y == 0) & ~yhat).sum()),
    }


def predict_open(frame: pd.DataFrame | None = None) -> int:
    """Score every shipment not yet delivered; store probability + top SHAP drivers."""
    mv, model = load_active("shipment_delay")
    s = build_frame() if frame is None else frame
    open_ = s[s["status"] != "delivered"]
    if open_.empty:
        return 0
    p = model.predict_proba(open_)
    contrib = model.contributions(open_)
    rows = []
    for i, (sid, pv) in enumerate(zip(open_["id"], p, strict=True)):
        c = contrib[i, :-1]
        top = np.argsort(-np.abs(c))[:4]
        drivers = [
            {
                "feature": FEATURES[j],
                "value": _jsonable(open_.iloc[i][FEATURES[j]]),
                "contribution": round(float(c[j]), 4),
            }
            for j in top
        ]
        rows.append(
            Prediction(
                model_name="shipment_delay",
                model_version_id=mv.id,
                entity_id=sid,
                value=float(pv),
                extra={"drivers": drivers, "late_flag": bool(pv >= model.threshold)},
            )
        )
    with session_scope() as sess:
        sess.query(Prediction).filter(Prediction.model_name == "shipment_delay").delete()
        sess.add_all(rows)
    return len(rows)


def _jsonable(v):
    if isinstance(v, (np.floating, float)):
        return round(float(v), 4)
    if isinstance(v, (np.integer, int)):
        return int(v)
    return str(v)
