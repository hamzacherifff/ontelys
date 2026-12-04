"""Explainable supplier risk score (0-100).

A deliberately *transparent* weighted scorecard rather than a black-box model: every component is a
named, bounded quantity with a documented transform, so a planner can see exactly why a supplier is
rated high-risk. Weights are expert-set (documented assumption) and sum to 1.

Components (each mapped to [0, 1]):

=====================  ======  ===========================================================
component              weight  definition
=====================  ======  ===========================================================
reliability            0.30    Bayesian-smoothed late rate, last 180 days: (late + 3) / (n + 10),
                               scaled so 0% -> 0 and >= 60% -> 1
delay_severity         0.10    mean delay of late shipments, last 180 days, / 10 days (capped)
trend                  0.10    late rate last 90d minus days 90-270, scaled +-25pp -> [0, 1]
concentration          0.15    share of the supplier's products for which it provides > 50% of volume
exposure               0.10    open PO value / max open PO value across suppliers
active_disruption      0.15    max severity of disruptions affecting the supplier now
predicted_delay        0.10    mean calibrated delay probability of its open shipments (ML model)
=====================  ======  ===========================================================

Bands: high >= 50, medium >= 30, otherwise low.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from ontelys.core.analytics import as_of, q
from ontelys.core.db import session_scope
from ontelys.core.models import SupplierRiskScore

WEIGHTS = {"reliability": 0.30, "delay_severity": 0.10, "trend": 0.10, "concentration": 0.15, "exposure": 0.10,
           "active_disruption": 0.15, "predicted_delay": 0.10}
assert abs(sum(WEIGHTS.values()) - 1) < 1e-9


def _band(score: float) -> str:
    return "high" if score >= 50 else "medium" if score >= 30 else "low"


def compute() -> dict[str, Any]:
    ref = as_of()
    sup = q("SELECT id, name, region FROM suppliers")
    sh = q("SELECT origin_id AS id, actual_arrival, delay_days FROM shipments WHERE status = 'delivered'")
    sh["actual_arrival"] = pd.to_datetime(sh["actual_arrival"])
    sh["late"] = sh["delay_days"] > 1
    age = (ref - sh["actual_arrival"]).dt.days

    def window(lo, hi):
        w = sh[(age >= lo) & (age < hi)]
        return w.groupby("id").agg(n=("late", "size"), late=("late", "sum"))

    w180, w90, wprev = window(0, 180), window(0, 90), window(90, 270)
    sev = sh[(age < 180) & sh["late"]].groupby("id")["delay_days"].mean()

    vol = q("SELECT supplier_id AS id, product_id, SUM(quantity) AS u FROM purchase_orders GROUP BY supplier_id, product_id")
    vol["share"] = vol["u"] / vol.groupby("product_id")["u"].transform("sum")
    conc = vol.groupby("id")["share"].apply(lambda s: float((s > 0.5).mean()))
    sole = q("SELECT supplier_id AS id, COUNT(*) AS n FROM supplier_products WHERE product_id IN (SELECT product_id "
             "FROM supplier_products GROUP BY product_id HAVING COUNT(*) = 1) GROUP BY supplier_id").set_index("id")["n"]
    openv = q("SELECT supplier_id AS id, SUM(quantity * unit_price) AS v FROM purchase_orders WHERE status IN "
              "('open', 'shipped') GROUP BY supplier_id").set_index("id")["v"]
    d = q("SELECT region, affected_entity_id, severity FROM disruptions WHERE start_date <= :r AND end_date >= :r",
          r=ref.date())
    pred = q("SELECT s.origin_id AS id, AVG(p.value) AS p FROM predictions p JOIN shipments s ON s.id = p.entity_id "
             "WHERE p.model_name = 'shipment_delay' GROUP BY s.origin_id").set_index("id")["p"]

    rows, records = [], []
    for _, s in sup.iterrows():
        sid = s["id"]
        n180 = float(w180["n"].get(sid, 0))
        late180 = float(w180["late"].get(sid, 0))
        rate = (late180 + 3) / (n180 + 10)
        r90 = (float(w90["late"].get(sid, 0)) + 3) / (float(w90["n"].get(sid, 0)) + 10)
        rprev = (float(wprev["late"].get(sid, 0)) + 3) / (float(wprev["n"].get(sid, 0)) + 10)
        dis = d[(d["affected_entity_id"] == sid) | (d["affected_entity_id"].isna() & (d["region"] == s["region"]))]
        raw = {"late_rate_180d": rate, "shipments_180d": n180, "mean_delay_when_late": float(sev.get(sid, 0) or 0),
               "late_rate_change_pp": (r90 - rprev) * 100, "dominant_share_of_products": float(conc.get(sid, 0)),
               "sole_source_products": int(sole.get(sid, 0)), "open_po_value": float(openv.get(sid, 0) or 0),
               "active_disruption_severity": float(dis["severity"].max()) if len(dis) else 0.0,
               "mean_predicted_delay_prob": None if pd.isna(pred.get(sid, np.nan)) else float(pred.get(sid))}
        comp = {
            "reliability": min(rate / 0.6, 1.0),
            "delay_severity": min(raw["mean_delay_when_late"] / 10, 1.0),
            "trend": float(np.clip(0.5 + (r90 - rprev) / 0.5, 0, 1)),
            "concentration": raw["dominant_share_of_products"],
            "exposure": 0.0,  # filled after max is known
            "active_disruption": raw["active_disruption_severity"],
            "predicted_delay": raw["mean_predicted_delay_prob"] or 0.0,
        }
        rows.append((sid, s["name"], comp, raw))
    max_open = max((r[3]["open_po_value"] for r in rows), default=0) or 1
    out = []
    for sid, name, comp, raw in rows:
        comp["exposure"] = raw["open_po_value"] / max_open
        contrib = {k: round(100 * WEIGHTS[k] * v, 2) for k, v in comp.items()}
        score = round(sum(contrib.values()), 1)
        components = {k: {"value": round(comp[k], 4), "weight": WEIGHTS[k], "points": contrib[k]} for k in comp}
        records.append(SupplierRiskScore(supplier_id=sid, score=score, band=_band(score),
                                         components={"components": components, "raw": raw}))
        out.append({"supplier_id": sid, "name": name, "score": score, "band": _band(score)})
    with session_scope() as sess:
        sess.query(SupplierRiskScore).delete()
        sess.add_all(records)
    out.sort(key=lambda r: -r["score"])
    return {"scored": len(out), "top": out[:5], "weights": WEIGHTS, "validation_synthetic": _validate(out)}


def _validate(out: list[dict]) -> dict | None:
    """SYNTHETIC-ONLY check: rank correlation between the score and the generator's true current
    unreliability (1 - latent reliability incl. drift). Uses evaluation-only ground truth."""
    import json

    from scipy.stats import spearmanr

    from ontelys.core.config import get_settings

    p = get_settings().data_dir / "_ground_truth" / "supplier_latent.json"
    if not p.exists():
        return None
    lat = json.loads(p.read_text())
    ids = [r["supplier_id"] for r in out if r["supplier_id"] in lat]
    true_unrel = [1 - (lat[i]["reliability"] + lat[i]["drift"]) for i in ids]
    score = [next(r["score"] for r in out if r["supplier_id"] == i) for i in ids]
    rho, pval = spearmanr(score, true_unrel)
    return {"spearman_rho_vs_true_unreliability": round(float(rho), 3), "p_value": float(pval), "n": len(ids)}


def latest_scores() -> list[dict[str, Any]]:
    df = q("SELECT r.supplier_id, s.name, s.country, s.region, r.score, r.band, r.components, r.computed_at "
           "FROM supplier_risk_scores r JOIN suppliers s ON s.id = r.supplier_id ORDER BY r.score DESC")
    out = []
    for r in df.to_dict(orient="records"):
        comps = r["components"]
        if isinstance(comps, str):
            import json

            comps = json.loads(comps)
        r["components"] = comps
        r["computed_at"] = str(r["computed_at"])
        out.append(r)
    return out
