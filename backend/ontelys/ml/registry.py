"""Model registry: versioned artifacts on disk + metadata/metrics in the database."""

from __future__ import annotations

import hashlib
import time
from pathlib import Path
from typing import Any

import joblib
import pandas as pd
from sqlalchemy import select, update

from ontelys.core.config import get_settings
from ontelys.core.db import session_scope
from ontelys.core.models import ModelVersion


def fingerprint(df: pd.DataFrame) -> str:
    """Stable hash of the training data (shape + a content sample) for reproducibility audits."""
    h = hashlib.sha256()
    h.update(str(df.shape).encode())
    h.update(pd.util.hash_pandas_object(df, index=False).values.tobytes())
    return h.hexdigest()


def register(
    name: str,
    algorithm: str,
    artifact: Any,
    *,
    params: dict,
    features: list[str],
    metrics: dict,
    baselines: dict,
    data_window: dict,
    data_fp: str,
    seconds: float,
    diagnostics: dict | None = None,
) -> int:
    root = Path(get_settings().artifacts_dir)
    root.mkdir(parents=True, exist_ok=True)
    with session_scope() as s:
        prev = (
            s.execute(
                select(ModelVersion.version)
                .where(ModelVersion.model_name == name)
                .order_by(ModelVersion.version.desc())
            )
            .scalars()
            .first()
        )
        version = (prev or 0) + 1
        path = root / f"{name}_v{version}.joblib"
        joblib.dump(artifact, path)
        s.execute(update(ModelVersion).where(ModelVersion.model_name == name).values(is_active=False))
        mv = ModelVersion(
            model_name=name,
            version=version,
            algorithm=algorithm,
            params=params,
            features=features,
            metrics=metrics,
            baselines=baselines,
            data_window=data_window,
            data_fingerprint=data_fp,
            artifact_path=str(path),
            is_active=True,
            training_seconds=round(seconds, 2),
            diagnostics=diagnostics or {},
        )
        s.add(mv)
        s.flush()
        return mv.id


_cache: dict[str, tuple[int, Any]] = {}


def load_active(name: str) -> tuple[ModelVersion, Any]:
    with session_scope() as s:
        mv = (
            s.execute(select(ModelVersion).where(ModelVersion.model_name == name, ModelVersion.is_active))
            .scalars()
            .first()
        )
        if mv is None:
            raise LookupError(f"no trained model '{name}'")
        s.expunge(mv)
    if name not in _cache or _cache[name][0] != mv.id:
        if not Path(mv.artifact_path).exists():
            raise LookupError(f"artifact for '{name}' v{mv.version} missing on disk; retrain required")
        _cache[name] = (mv.id, joblib.load(mv.artifact_path))
    return mv, _cache[name][1]


def train_all() -> dict[str, Any]:
    """Train every model in dependency order. Delay model before risk (risk uses its predictions)."""
    from ontelys.ml import anomaly, delay, forecast, risk

    out: dict[str, Any] = {}
    for name, fn in (
        ("demand_forecast", forecast.train),
        ("shipment_delay", delay.train),
        ("anomaly", anomaly.train),
        ("supplier_risk", risk.compute),
    ):
        t = time.perf_counter()
        out[name] = fn()
        out[name]["_seconds"] = round(time.perf_counter() - t, 1)
    return out
