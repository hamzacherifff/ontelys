"""Weekly demand forecasting with LightGBM (direct multi-horizon strategy).

Design
------
* Unit of forecast: weekly units per (warehouse, product) series, horizons h = 1..4 weeks.
* **Direct strategy**: one model per horizon. The model for horizon h only sees information available
  at the forecast origin t (lags y_t, y_{t-1}, ... and rolling statistics up to t), so no feature
  ever peeks at the future. Seasonality enters through the target week's calendar encoding and the
  same-week-last-year value y_{t+h-52}.
* Objective: Poisson (counts, non-negative). Intervals: quantile models (q=0.1, q=0.9) conformalized on
  the validation window (CQR) for a nominal 80% prediction interval; empirical coverage on the test
  window is reported, not assumed.
* Validation: strictly temporal. Train < validation (early stopping) < test (last 12 weeks).
* Baselines: naive (last week), seasonal naive (same week last year), 4-week moving average.
  Metrics: MAE, RMSE, WAPE, MASE (scaled by in-sample naive MAE), bias.
"""

from __future__ import annotations

import time
from typing import Any

import lightgbm as lgb
import numpy as np
import pandas as pd

from ontelys.core.analytics import q
from ontelys.core.db import session_scope
from ontelys.core.models import Prediction
from ontelys.ml.registry import fingerprint, load_active, register

HORIZONS = (1, 2, 3, 4)
TEST_WEEKS = 12
VAL_WEEKS = 8
SEED = 7
FEATURES = [
    "lag_0",
    "lag_1",
    "lag_2",
    "lag_3",
    "rmean_4",
    "rmean_8",
    "rstd_4",
    "rmean_26",
    "seasonal",
    "woy_sin",
    "woy_cos",
    "month",
    "wh_code",
    "prod_code",
    "cat_code",
    "imputed_share",
]
PARAMS = dict(
    objective="poisson",
    learning_rate=0.05,
    num_leaves=31,
    min_data_in_leaf=40,
    feature_fraction=0.9,
    bagging_fraction=0.9,
    bagging_freq=1,
    lambda_l2=1.0,
    verbose=-1,
    seed=SEED,
)


def weekly_series() -> pd.DataFrame:
    d = q("SELECT date, warehouse_id, product_id, units, imputed FROM demand_daily")
    d["date"] = pd.to_datetime(d["date"])
    d["week"] = d["date"].dt.to_period("W-SUN").dt.end_time.dt.normalize()
    w = (
        d.groupby(["warehouse_id", "product_id", "week"])
        .agg(units=("units", "sum"), days=("units", "size"), imputed_share=("imputed", "mean"))
        .reset_index()
    )
    w = w[w["days"] == 7].drop(columns="days")  # complete weeks only
    cat = q("SELECT id AS product_id, category FROM products")
    return (
        w.merge(cat, on="product_id")
        .sort_values(["warehouse_id", "product_id", "week"])
        .reset_index(drop=True)
    )


def make_features(w: pd.DataFrame, h: int) -> pd.DataFrame:
    """Rows indexed by forecast origin week t; target = units at t+h. Only past info in features."""
    g = w.groupby(["warehouse_id", "product_id"], sort=False)["units"]
    f = w[["warehouse_id", "product_id", "week", "category", "units", "imputed_share"]].copy()
    for k in range(4):
        f[f"lag_{k}"] = g.shift(k)
    f["rmean_4"] = g.transform(lambda s: s.rolling(4, min_periods=4).mean())
    f["rmean_8"] = g.transform(lambda s: s.rolling(8, min_periods=8).mean())
    f["rstd_4"] = g.transform(lambda s: s.rolling(4, min_periods=4).std())
    f["rmean_26"] = g.transform(lambda s: s.rolling(26, min_periods=8).mean())
    f["seasonal"] = g.shift(52 - h)  # value in the same week last year as the *target* week
    f["target"] = g.shift(-h)
    f["target_week"] = f["week"] + pd.Timedelta(weeks=h)
    woy = f["target_week"].dt.isocalendar().week.astype(float)
    f["woy_sin"], f["woy_cos"] = np.sin(2 * np.pi * woy / 52.18), np.cos(2 * np.pi * woy / 52.18)
    f["month"] = f["target_week"].dt.month
    f["wh_code"] = f["warehouse_id"].astype("category").cat.codes
    f["prod_code"] = f["product_id"].astype("category").cat.codes
    f["cat_code"] = f["category"].astype("category").cat.codes
    f["h"] = h
    return f[f["rmean_8"].notna()]


def _metrics(y: np.ndarray, p: np.ndarray, scale: float) -> dict[str, float]:
    err = p - y
    return {
        "mae": float(np.mean(np.abs(err))),
        "rmse": float(np.sqrt(np.mean(err**2))),
        "wape": float(np.sum(np.abs(err)) / max(np.sum(np.abs(y)), 1e-9)),
        "mase": float(np.mean(np.abs(err)) / scale) if scale else float("nan"),
        "bias": float(np.mean(err)),
    }


def train() -> dict[str, Any]:
    t0 = time.perf_counter()
    w = weekly_series()
    weeks = np.sort(w["week"].unique())
    test_start = weeks[-TEST_WEEKS]
    val_start = weeks[-TEST_WEEKS - VAL_WEEKS]
    models, metrics, baselines, coverage = {}, {}, {}, {}
    all_test = []
    importance: dict[str, float] = dict.fromkeys(FEATURES, 0.0)
    for h in HORIZONS:
        f = make_features(w, h).dropna(subset=["target"])
        tr = f[f["target_week"] < val_start]
        va = f[(f["target_week"] >= val_start) & (f["target_week"] < test_start)]
        te = f[f["target_week"] >= test_start]
        if tr.empty or va.empty or te.empty:
            raise ValueError(
                f"not enough history for a temporal split ({len(weeks)} weeks); need > {TEST_WEEKS + VAL_WEEKS + 8 + 4}"
            )
        dtr = lgb.Dataset(tr[FEATURES], tr["target"])
        dva = lgb.Dataset(va[FEATURES], va["target"], reference=dtr)
        m = lgb.train(PARAMS, dtr, 1500, valid_sets=[dva], callbacks=[lgb.early_stopping(50, verbose=False)])
        best = m.best_iteration
        # refit on train+val with the selected number of rounds (test stays untouched)
        trva = pd.concat([tr, va])
        m = lgb.train(PARAMS, lgb.Dataset(trva[FEATURES], trva["target"]), best)
        # Conformalized quantile regression (Romano et al., 2019): quantile models are fit on the
        # training window only, then widened by the conformity-score quantile measured on the
        # held-out validation window, which restores the nominal coverage under exchangeability.
        qlo = lgb.train(
            {**PARAMS, "objective": "quantile", "alpha": 0.1}, lgb.Dataset(tr[FEATURES], tr["target"]), best
        )
        qhi = lgb.train(
            {**PARAMS, "objective": "quantile", "alpha": 0.9}, lgb.Dataset(tr[FEATURES], tr["target"]), best
        )
        e = np.maximum(qlo.predict(va[FEATURES]) - va["target"], va["target"] - qhi.predict(va[FEATURES]))
        n_cal = len(e)
        cqr = float(np.quantile(e, min(1.0, 0.8 * (1 + 1 / n_cal))))
        models[h] = {"point": m, "lo": qlo, "hi": qhi, "cqr": cqr, "best_iteration": best}
        for k, v in zip(FEATURES, m.feature_importance("gain"), strict=True):
            importance[k] += float(v)

        y = te["target"].to_numpy()
        p = m.predict(te[FEATURES])
        lo = np.clip(np.minimum(qlo.predict(te[FEATURES]) - cqr, p), 0, None)
        hi = np.maximum(qhi.predict(te[FEATURES]) + cqr, p)
        scale = float(
            np.mean(
                np.abs(
                    trva["lag_0"] - trva.groupby(["warehouse_id", "product_id"])["lag_0"].shift(1)
                ).dropna()
            )
        )
        metrics[f"h{h}"] = _metrics(y, p, scale)
        coverage[f"h{h}"] = float(np.mean((y >= lo) & (y <= hi)))
        baselines[f"h{h}"] = {
            "naive": _metrics(y, te["lag_0"].to_numpy(), scale),
            "seasonal_naive": _metrics(y[te["seasonal"].notna()], te["seasonal"].dropna().to_numpy(), scale),
            "moving_avg_4": _metrics(y, te["rmean_4"].to_numpy(), scale),
        }
        all_test.append(
            te.assign(pred=p, lo=lo, hi=hi)[
                ["warehouse_id", "product_id", "target_week", "target", "pred", "lo", "hi", "h"]
            ]
        )
    test_df = pd.concat(all_test)
    overall = {
        k: float(np.mean([metrics[f"h{h}"][k] for h in HORIZONS])) for k in ("mae", "rmse", "wape", "mase")
    }
    overall["interval_coverage_80"] = float(np.mean(list(coverage.values())))
    base_overall = {
        b: {k: float(np.mean([baselines[f"h{h}"][b][k] for h in HORIZONS])) for k in ("mae", "wape", "mase")}
        for b in ("naive", "seasonal_naive", "moving_avg_4")
    }
    # sample backtest for 6 series (h=1) for charts
    h1 = test_df[test_df["h"] == 1]
    top = w.groupby(["warehouse_id", "product_id"])["units"].sum().sort_values(ascending=False).index[:6]
    backtest = []
    for wh, pr in top:
        s = h1[(h1["warehouse_id"] == wh) & (h1["product_id"] == pr)].sort_values("target_week")
        backtest.append(
            {
                "series": f"{wh}|{pr}",
                "weeks": [d.date().isoformat() for d in s["target_week"]],
                "actual": s["target"].round(1).tolist(),
                "pred": s["pred"].round(1).tolist(),
                "lo": s["lo"].round(1).tolist(),
                "hi": s["hi"].round(1).tolist(),
            }
        )
    tot = sum(importance.values()) or 1
    mv_id = register(
        "demand_forecast",
        "LightGBM (Poisson) direct multi-horizon + quantile PI",
        {"models": models, "features": FEATURES},
        params={
            **PARAMS,
            "horizons": list(HORIZONS),
            "best_iterations": {h: models[h]["best_iteration"] for h in HORIZONS},
        },
        features=FEATURES,
        metrics={"overall": overall, "by_horizon": metrics, "interval_coverage_80": coverage},
        baselines={"overall": base_overall, "by_horizon": baselines},
        data_window={
            "train_end": str(pd.Timestamp(val_start).date()),
            "val_start": str(pd.Timestamp(val_start).date()),
            "test_start": str(pd.Timestamp(test_start).date()),
            "test_end": str(pd.Timestamp(weeks[-1]).date()),
            "n_series": int(w.groupby(["warehouse_id", "product_id"]).ngroups),
            "n_weeks": int(len(weeks)),
        },
        data_fp=fingerprint(w[["warehouse_id", "product_id", "week", "units"]]),
        seconds=time.perf_counter() - t0,
        diagnostics={
            "feature_importance": {
                k: round(v / tot, 4) for k, v in sorted(importance.items(), key=lambda x: -x[1])
            },
            "backtest": backtest,
        },
    )
    n = predict_future(mv_id, w)
    return {
        "model_version_id": mv_id,
        "overall": overall,
        "baselines": base_overall,
        "predictions_written": n,
    }


def predict_future(mv_id: int | None = None, w: pd.DataFrame | None = None) -> int:
    """Forecast the next 4 weeks for every series from the latest complete week and store them."""
    mv, art = load_active("demand_forecast")
    w = weekly_series() if w is None else w
    last = w["week"].max()
    rows = []
    for h in HORIZONS:
        f = make_features(w, h)
        f = f[f["week"] == last]
        m = art["models"][h]
        p = m["point"].predict(f[FEATURES])
        lo = np.minimum(m["lo"].predict(f[FEATURES]) - m["cqr"], p)
        hi = np.maximum(m["hi"].predict(f[FEATURES]) + m["cqr"], p)
        for (wh, pr, tw), pv, lv, hv in zip(
            f[["warehouse_id", "product_id", "target_week"]].itertuples(index=False), p, lo, hi, strict=True
        ):
            rows.append(
                Prediction(
                    model_name="demand_forecast",
                    model_version_id=mv.id,
                    entity_id=f"{wh}|{pr}",
                    target_date=tw.date(),
                    value=float(pv),
                    lower=float(max(lv, 0)),
                    upper=float(hv),
                    extra={"h": h},
                )
            )
    with session_scope() as s:
        s.query(Prediction).filter(Prediction.model_name == "demand_forecast").delete()
        s.add_all(rows)
    return len(rows)


def series_view(warehouse_id: str, product_id: str) -> dict[str, Any]:
    """History (weekly) + stored forecast for one series."""
    hist = q(
        "SELECT date, units FROM demand_daily WHERE warehouse_id = :w AND product_id = :p ORDER BY date",
        w=warehouse_id,
        p=product_id,
    )
    hist["date"] = pd.to_datetime(hist["date"])
    wk = (
        hist.set_index("date")["units"].resample("W-SUN").sum().iloc[1:-1]
        if len(hist)
        else pd.Series(dtype=float)
    )
    fc = q(
        "SELECT target_date, value, lower, upper FROM predictions WHERE model_name = 'demand_forecast' "
        "AND entity_id = :e ORDER BY target_date",
        e=f"{warehouse_id}|{product_id}",
    )
    return {
        "warehouse_id": warehouse_id,
        "product_id": product_id,
        "history": {
            "weeks": [d.date().isoformat() for d in wk.index[-78:]],
            "units": wk.iloc[-78:].round(1).tolist(),
        },
        "forecast": {
            "weeks": [str(x)[:10] for x in fc["target_date"]],
            "value": fc["value"].round(1).tolist(),
            "lower": fc["lower"].round(1).tolist(),
            "upper": fc["upper"].round(1).tolist(),
        },
        "interval": "nominal 80% prediction interval (conformalized quantile regression); see model card for empirical test coverage",
    }


def daily_forecast_matrix() -> pd.DataFrame:
    """Expected daily demand per (warehouse, product) over the next 4 weeks (forecast / 7)."""
    fc = q("SELECT entity_id, value, lower, upper FROM predictions WHERE model_name = 'demand_forecast'")
    if fc.empty:
        raise LookupError("no demand forecasts stored; train the model first")
    fc[["warehouse_id", "product_id"]] = fc["entity_id"].str.split("|", expand=True)
    g = (
        fc.groupby(["warehouse_id", "product_id"])
        .agg(weekly=("value", "mean"), lo=("lower", "mean"), hi=("upper", "mean"))
        .reset_index()
    )
    g["daily"] = g["weekly"] / 7
    # implied daily std from the 80% interval of a weekly total: (hi-lo)/(2*1.2816), / sqrt(7) per day
    g["daily_sd"] = ((g["hi"] - g["lo"]) / (2 * 1.2816) / np.sqrt(7)).clip(lower=0.5)
    return g
