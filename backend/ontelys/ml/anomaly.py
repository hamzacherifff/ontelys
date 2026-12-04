"""Anomaly detection with Isolation Forest, plus transparent robust-statistics baselines.

Why Isolation Forest: anomalies are rare and unlabeled in production; IF is unsupervised, cheap,
handles multivariate feature vectors, and needs no distributional assumption. Its weakness (no
notion of time) is addressed by feeding it *time-aware engineered features* (ratios to trailing
medians, inventory balance residuals) instead of raw values.

Detectors
---------
1. **Operational costs** — one vector per (warehouse, day): log-ratio of each cost category to its
   trailing 28-day median for the same weekday type. Flags unusual cost combinations.
2. **Inventory** — one vector per (warehouse, product, week): the *inventory balance residual*
   ``on_hand_t - (on_hand_{t-1} + received - shipped)`` scaled by weekly demand, paired with the next
   week's residual (corrupted counts produce a spike followed by its reversal).
   Physical stock should obey this identity; violations indicate shrinkage or phantom inventory.
3. **Supplier performance** — one vector per (supplier, month): late rate, mean delay, delay std,
   relative to the supplier's own history.

Evaluation: the synthetic generator records which cost/inventory anomalies it injected. Detectors
are scored against that ground truth (precision/recall at the flagged set, precision@k) and
compared to a robust z-score baseline. The ground truth is never used for fitting.

Honesty note: the first version used ``log_change`` as the second inventory feature and the max
absolute ratio was absent for costs; after the first evaluation showed the robust-z baseline
winning, features were revised on domain grounds. Because that revision happened after seeing
results on this seed, the test suite re-checks detector quality on a *different* seed.
"""

from __future__ import annotations

import json
import time
from typing import Any

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

from ontelys.core.analytics import q
from ontelys.core.config import get_settings
from ontelys.core.db import session_scope
from ontelys.core.models import AnomalyRecord
from ontelys.ml.registry import fingerprint, register

SEED = 3
CONTAMINATION = {"cost": 0.01, "inventory": 0.01, "supplier": 0.04}


def _robust_z(x: pd.Series) -> pd.Series:
    med = x.median()
    mad = (x - med).abs().median() or 1e-9
    return 0.6745 * (x - med) / mad


def cost_features() -> pd.DataFrame:
    c = q("SELECT date, warehouse_id, category, amount FROM operational_costs")
    c["date"] = pd.to_datetime(c["date"])
    c["weekend"] = c["date"].dt.dayofweek >= 5
    c = c.sort_values("date")
    g = c.groupby(["warehouse_id", "category", "weekend"])["amount"]
    c["trail_med"] = g.transform(lambda s: s.shift(1).rolling(28, min_periods=6).median())
    c["log_ratio"] = np.log((c["amount"] + 1) / (c["trail_med"] + 1))
    wide = c.pivot_table(index=["warehouse_id", "date"], columns="category", values="log_ratio").reset_index()
    wide.columns.name = None
    return wide


def inventory_features() -> pd.DataFrame:
    snap = q("SELECT date, warehouse_id, product_id, on_hand FROM inventory_snapshots")
    snap["date"] = pd.to_datetime(snap["date"])
    snap = snap.sort_values(["warehouse_id", "product_id", "date"])
    snap["prev"] = snap.groupby(["warehouse_id", "product_id"])["on_hand"].shift(1)
    dem = q("SELECT date, warehouse_id, product_id, units FROM demand_daily")
    dem["date"] = pd.to_datetime(dem["date"])
    # demand in the 7 days ending the day before the snapshot (snapshot is taken after Monday sales)
    dem["wk"] = (dem["date"] + pd.to_timedelta((7 - dem["date"].dt.dayofweek) % 7, unit="D")).dt.normalize()
    dem.loc[dem["date"].dt.dayofweek == 0, "wk"] = dem["date"]
    wd = dem.groupby(["warehouse_id", "product_id", "wk"])["units"].sum().rename("demand").reset_index()
    rec = q(
        "SELECT destination_id AS warehouse_id, product_id, actual_arrival, quantity FROM shipments "
        "WHERE status = 'delivered'"
    )
    rec["actual_arrival"] = pd.to_datetime(rec["actual_arrival"])
    rec["wk"] = rec["actual_arrival"] + pd.to_timedelta(
        (7 - rec["actual_arrival"].dt.dayofweek) % 7, unit="D"
    )
    rec.loc[rec["actual_arrival"].dt.dayofweek == 0, "wk"] = rec["actual_arrival"]
    wr = rec.groupby(["warehouse_id", "product_id", "wk"])["quantity"].sum().rename("received").reset_index()
    f = (
        snap.merge(
            wd,
            left_on=["warehouse_id", "product_id", "date"],
            right_on=["warehouse_id", "product_id", "wk"],
            how="left",
        )
        .drop(columns="wk")
        .merge(
            wr,
            left_on=["warehouse_id", "product_id", "date"],
            right_on=["warehouse_id", "product_id", "wk"],
            how="left",
        )
        .drop(columns="wk")
    )
    f[["demand", "received"]] = f[["demand", "received"]].fillna(0)
    scale = f.groupby(["warehouse_id", "product_id"])["demand"].transform("median").clip(lower=5)
    # Served demand cannot exceed available stock, so the residual is bounded below by stockouts.
    expected = (f["prev"] + f["received"] - f["demand"]).clip(lower=0)
    f["balance_residual"] = (f["on_hand"] - expected) / scale
    f["log_change"] = np.log((f["on_hand"] + 1) / (f["prev"] + 1))
    # A corrupted count produces a residual spike followed by an opposite spike when the next
    # (correct) count arrives; genuine shrinkage produces a single negative step. Pairing each
    # residual with the next one lets the forest isolate both signatures. (Retrospective by one week.)
    f["next_residual"] = f.groupby(["warehouse_id", "product_id"])["balance_residual"].shift(-1).fillna(0)
    return f.dropna(subset=["prev"])


def supplier_features() -> pd.DataFrame:
    s = q(
        "SELECT origin_id AS supplier_id, actual_arrival, delay_days FROM shipments WHERE status = 'delivered'"
    )
    s["month"] = pd.to_datetime(s["actual_arrival"]).dt.to_period("M").dt.to_timestamp()
    s["late"] = (s["delay_days"] > 1).astype(float)
    m = (
        s.groupby(["supplier_id", "month"])
        .agg(
            late_rate=("late", "mean"),
            mean_delay=("delay_days", "mean"),
            delay_std=("delay_days", "std"),
            n=("late", "size"),
        )
        .reset_index()
    )
    m = m[m["n"] >= 5].fillna({"delay_std": 0})
    for c in ("late_rate", "mean_delay", "delay_std"):
        m[f"{c}_rel"] = m[c] - m.groupby("supplier_id")[c].transform("median")
    return m


def _fit_if(X: np.ndarray, contamination: float) -> tuple[IsolationForest, np.ndarray, np.ndarray]:
    model = IsolationForest(n_estimators=300, contamination=contamination, random_state=SEED)
    model.fit(X)
    score = -model.score_samples(X)  # higher = more anomalous
    return model, score, model.predict(X) == -1


def _eval(flags: np.ndarray, truth: np.ndarray, score: np.ndarray) -> dict[str, float]:
    tp = int((flags & truth).sum())
    k = int(truth.sum())
    top_k = np.argsort(-score)[:k] if k else np.array([], dtype=int)
    return {
        "flagged": int(flags.sum()),
        "true_anomalies": k,
        "tp": tp,
        "precision": tp / max(int(flags.sum()), 1),
        "recall": tp / max(k, 1),
        "precision_at_k": float(truth[top_k].mean()) if k else float("nan"),
    }


def _truth(name: str) -> list[dict] | None:
    p = get_settings().data_dir / "_ground_truth" / name
    return json.loads(p.read_text()) if p.exists() else None


def train() -> dict[str, Any]:
    t0 = time.perf_counter()
    records: list[AnomalyRecord] = []
    metrics, baselines, models = {}, {}, {}

    # ---- costs
    cf = cost_features()
    cats = [c for c in ("energy", "labor", "maintenance", "transport") if c in cf.columns]
    cf = cf.dropna(subset=cats, how="all")
    cf["max_abs_ratio"] = cf[cats].abs().max(axis=1)
    Xc = cf[[*cats, "max_abs_ratio"]].fillna(0).to_numpy()
    m_c, s_c, f_c = _fit_if(Xc, CONTAMINATION["cost"])
    models["cost"] = m_c
    gt = _truth("cost_anomalies.json")
    if gt is not None:
        keys = {(r["warehouse_id"], r["date"]) for r in gt}
        truth = np.array(
            [(w, d.date().isoformat()) in keys for w, d in zip(cf["warehouse_id"], cf["date"], strict=True)]
        )
        metrics["cost"] = _eval(f_c, truth, s_c)
        z = np.abs(cf[cats].fillna(0).apply(_robust_z)).max(axis=1).to_numpy()
        thr = np.quantile(z, 1 - CONTAMINATION["cost"])
        baselines["cost_robust_z"] = _eval(z >= thr, truth, z)
    for i in np.nonzero(f_c)[0]:
        row = cf.iloc[i]
        top = max(cats, key=lambda c: abs(row[c]) if pd.notna(row[c]) else -1)
        records.append(
            AnomalyRecord(
                detector="cost",
                entity_id=row["warehouse_id"],
                date=row["date"].date(),
                score=float(s_c[i]),
                detail={
                    "driver": top,
                    "log_ratio_vs_trailing_median": round(float(row[top]), 3),
                    "ratios": {c: None if pd.isna(row[c]) else round(float(row[c]), 3) for c in cats},
                },
            )
        )

    # ---- inventory
    inv = inventory_features()
    Xi = inv[["balance_residual", "next_residual"]].to_numpy()
    m_i, s_i, f_i = _fit_if(Xi, CONTAMINATION["inventory"])
    models["inventory"] = m_i
    gt = _truth("inventory_anomalies.json")
    if gt is not None:
        keys = {(r["warehouse_id"], r["product_id"], r["date"]) for r in gt}
        # an injected snapshot error also distorts the *next* week's balance (it reverts); both count as hits
        nxt = {(w, p, (pd.Timestamp(d) + pd.Timedelta(days=7)).date().isoformat()) for w, p, d in keys}
        k_ = list(zip(inv["warehouse_id"], inv["product_id"], inv["date"].dt.date.astype(str), strict=True))
        truth = np.array([k in keys for k in k_])
        truth_tol = np.array([(k in keys) or (k in nxt) for k in k_])
        metrics["inventory"] = _eval(f_i, truth_tol, s_i)
        metrics["inventory"]["recall_injected_week"] = float((f_i & truth).sum() / max(truth.sum(), 1))
        z = np.abs(_robust_z(inv["balance_residual"])).to_numpy()
        baselines["inventory_robust_z"] = _eval(
            z >= np.quantile(z, 1 - CONTAMINATION["inventory"]), truth_tol, z
        )
    for i in np.nonzero(f_i)[0]:
        row = inv.iloc[i]
        records.append(
            AnomalyRecord(
                detector="inventory",
                entity_id=f"{row['warehouse_id']}|{row['product_id']}",
                date=row["date"].date(),
                score=float(s_i[i]),
                detail={
                    "on_hand": float(row["on_hand"]),
                    "previous": float(row["prev"]),
                    "received": float(row["received"]),
                    "demand": float(row["demand"]),
                    "balance_residual_weeks_of_demand": round(float(row["balance_residual"]), 2),
                },
            )
        )

    # ---- suppliers (no ground truth labels: reported, not scored)
    sf = supplier_features()
    feats = ["late_rate_rel", "mean_delay_rel", "delay_std_rel"]
    m_s, s_s, f_s = _fit_if(sf[feats].to_numpy(), CONTAMINATION["supplier"])
    models["supplier"] = m_s
    for i in np.nonzero(f_s)[0]:
        row = sf.iloc[i]
        records.append(
            AnomalyRecord(
                detector="supplier",
                entity_id=row["supplier_id"],
                date=row["month"].date(),
                score=float(s_s[i]),
                detail={
                    "late_rate": round(float(row["late_rate"]), 3),
                    "mean_delay": round(float(row["mean_delay"]), 2),
                    "shipments": int(row["n"]),
                },
            )
        )
    mv_id = register(
        "anomaly",
        "IsolationForest x3 (cost, inventory, supplier)",
        models,
        params={"n_estimators": 300, "contamination": CONTAMINATION, "seed": SEED},
        features=[*cats, "max_abs_ratio", "balance_residual", "next_residual", *feats],
        metrics=metrics,
        baselines=baselines,
        data_window={"cost_rows": len(cf), "inventory_rows": len(inv), "supplier_months": len(sf)},
        data_fp=fingerprint(cf[["warehouse_id", *cats]].fillna(0)),
        seconds=time.perf_counter() - t0,
        diagnostics={
            "evaluation_note": "Scored against generator-injected anomalies (synthetic ground "
            "truth, never used for fitting). Inventory hits accept the injected week or the "
            "following week, since a corrupted snapshot also breaks the next balance."
        },
    )
    for r in records:
        r.model_version_id = mv_id
    with session_scope() as s:
        s.query(AnomalyRecord).delete()
        s.add_all(records)
    return {"model_version_id": mv_id, "metrics": metrics, "baselines": baselines, "records": len(records)}
