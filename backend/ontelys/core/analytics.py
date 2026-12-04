"""Small helpers for read-only analytical queries (parameterised SQL -> pandas)."""

from __future__ import annotations

from typing import Any

import pandas as pd
from sqlalchemy import text

from ontelys.core.db import get_engine


def q(sql: str, **params: Any) -> pd.DataFrame:
    """Run a parameterised, read-only query. Never interpolate user input into ``sql``."""
    with get_engine().connect() as conn:
        return pd.read_sql(text(sql), conn, params=params)


def scalar(sql: str, **params: Any) -> Any:
    with get_engine().connect() as conn:
        return conn.execute(text(sql), params).scalar()


def as_of() -> pd.Timestamp:
    """Reference date of the dataset (latest demand date). The demo world is frozen in time."""
    v = scalar("SELECT MAX(date) FROM demand_daily")
    return pd.Timestamp(v) if v else pd.Timestamp.today().normalize()


def data_version() -> int:
    """Monotonic id that changes whenever a pipeline writes data (used for cache invalidation)."""
    return int(scalar("SELECT COALESCE(MAX(id), 0) FROM pipeline_runs WHERE status = 'success'") or 0)
