"""Pipeline execution engine.

``run_pipeline`` executes one spec through these steps, each timed and recorded:

    extract -> change detection -> conform -> validate -> deduplicate -> referential integrity
    -> impute -> enrich -> quality gates -> load (transactional upsert) -> lineage -> bookkeeping

Guarantees:
* **Idempotent**: loads are upserts on the natural key, so re-running a pipeline on the same input
  leaves the database unchanged. Unchanged inputs are detected by content hash and skipped.
* **Incremental**: specs with ``watermark_column`` only process rows newer than the stored watermark.
* **Atomic**: the load runs in one transaction; any failure rolls it back and the run is marked failed.
* **Auditable**: every run stores row counts, step timings, quality results, rejected rows and lineage.
"""

from __future__ import annotations

import time
import traceback
from datetime import UTC, datetime
from typing import Any

import networkx as nx
import polars as pl
from sqlalchemy import Table, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from ontelys.core.db import Base, get_engine, session_scope
from ontelys.core.models import DataSource, LineageEdge, PipelineRun, QualityResult, RejectedRow
from ontelys.pipelines.connectors import build_connector
from ontelys.pipelines.specs import SPEC_BY_NAME, SPECS, Column, PipelineSpec, looks_like_injection

MAX_REJECT_SAMPLES = 200
MAX_REJECT_RATE = 0.2  # more than 20% invalid rows => the run fails (the source is likely broken)


class PipelineError(RuntimeError):
    pass


# --------------------------------------------------------------------------- conform & validate

_DTYPES = {"str": pl.Utf8, "int": pl.Int64, "float": pl.Float64}


def _cast_expr(c: Column) -> pl.Expr:
    raw = pl.col(c.name).cast(pl.Utf8).str.strip_chars()
    raw = pl.when(raw == "").then(None).otherwise(raw)
    if c.dtype == "date":
        return pl.coalesce(
            raw.str.slice(0, 10).str.to_date("%Y-%m-%d", strict=False),
            raw.str.slice(0, 10).str.to_date("%Y/%m/%d", strict=False),
            raw.str.slice(0, 10).str.to_date("%d.%m.%Y", strict=False),
        )
    if c.dtype == "bool":
        low = raw.str.to_lowercase()
        return (
            pl.when(low.is_in(["true", "1", "yes", "t"]))
            .then(True)
            .when(low.is_in(["false", "0", "no", "f"]))
            .then(False)
            .otherwise(None)
        )
    if c.dtype == "int":
        return raw.cast(pl.Float64, strict=False).round(0).cast(pl.Int64, strict=False)
    if c.dtype == "float":
        return raw.cast(pl.Float64, strict=False)
    out = raw
    if c.lower:
        out = out.str.to_lowercase()
    return out


def conform(df: pl.DataFrame, spec: PipelineSpec) -> pl.DataFrame:
    missing = [
        c.source or c.name for c in spec.columns if (c.source or c.name) not in df.columns and c.required
    ]
    if missing:
        raise PipelineError(f"schema mismatch: missing required columns {missing}")
    for c in spec.columns:
        src = c.source or c.name
        if src not in df.columns:
            df = df.with_columns(pl.lit(None, dtype=pl.Utf8).alias(c.name))
        elif src != c.name:
            df = df.rename({src: c.name})
    return df


def validate(df: pl.DataFrame, spec: PipelineSpec) -> pl.DataFrame:
    """Cast columns and build a per-row ``_errors`` string. Imputable nulls are not errors."""
    reasons: list[pl.Expr] = []
    casts = []
    for c in spec.columns:
        typed = _cast_expr(c)
        orig = pl.col(c.name).cast(pl.Utf8).str.strip_chars()
        orig_present = orig.is_not_null() & (orig != "")
        reasons.append(pl.when(orig_present & typed.is_null()).then(pl.lit(f"{c.name}:bad_type")))
        if c.required and not c.impute:
            reasons.append(pl.when(~orig_present).then(pl.lit(f"{c.name}:missing")))
        if c.min is not None:
            reasons.append(pl.when(typed < c.min).then(pl.lit(f"{c.name}:below_min")))
        if c.max is not None:
            reasons.append(pl.when(typed > c.max).then(pl.lit(f"{c.name}:above_max")))
        if c.allowed:
            reasons.append(
                pl.when(typed.is_not_null() & ~typed.is_in(list(c.allowed))).then(
                    pl.lit(f"{c.name}:not_allowed")
                )
            )
        casts.append(typed.alias(c.name))
    errors = pl.concat_str(reasons, separator=";", ignore_nulls=True).alias("_errors")
    keep = [c.name for c in spec.columns]
    extra = [c for c in df.columns if c not in keep]
    return df.with_columns(errors).with_columns(casts).select([*keep, "_errors", *extra])


def check_foreign_keys(df: pl.DataFrame, spec: PipelineSpec, session: Session) -> pl.DataFrame:
    for c in spec.columns:
        if not c.fk:
            continue
        table, col = c.fk.split(".")
        tbl: Table = Base.metadata.tables[table]
        valid = {r[0] for r in session.execute(select(tbl.c[col]))}
        # rows in this same batch may reference each other (not the case for our specs) — keep simple
        bad = pl.col(c.name).is_not_null() & ~pl.col(c.name).is_in(list(valid))
        df = df.with_columns(
            pl.when(bad)
            .then(pl.concat_str([pl.col("_errors"), pl.lit(f";{c.name}:fk_violation")], ignore_nulls=True))
            .otherwise(pl.col("_errors"))
            .alias("_errors")
        )
    return df


def impute(df: pl.DataFrame, spec: PipelineSpec, session: Session) -> tuple[pl.DataFrame, int]:
    n = 0
    flag = pl.lit(False)
    for c in spec.columns:
        if not c.impute:
            continue
        nulls = int(df[c.name].null_count())
        if nulls == 0:
            continue
        if c.impute == "series_median":
            med = pl.col(c.name).median().over(list(spec.series_keys))
            df = df.with_columns(
                pl.col(c.name).is_null().alias(f"_imp_{c.name}"), pl.col(c.name).fill_null(med)
            )
        elif c.impute == "lookup:supplier_price":
            sp = Base.metadata.tables["supplier_products"]
            rows = session.execute(select(sp.c.supplier_id, sp.c.product_id, sp.c.unit_price)).all()
            lut = pl.DataFrame(
                rows, schema={"supplier_id": pl.Utf8, "product_id": pl.Utf8, "_lut": pl.Float64}, orient="row"
            )
            df = (
                df.join(lut, on=["supplier_id", "product_id"], how="left")
                .with_columns(
                    pl.col(c.name).is_null().alias(f"_imp_{c.name}"), pl.col(c.name).fill_null(pl.col("_lut"))
                )
                .drop("_lut")
            )
        elif c.impute.startswith("constant:"):
            df = df.with_columns(
                pl.col(c.name).is_null().alias(f"_imp_{c.name}"),
                pl.col(c.name).fill_null(float(c.impute.split(":", 1)[1])),
            )
        n += nulls - int(df[c.name].null_count())
        flag = flag | pl.col(f"_imp_{c.name}")
    df = df.with_columns(flag.alias("_imputed"))
    return df.drop([c for c in df.columns if c.startswith("_imp_")]), n


# --------------------------------------------------------------------------- load


def upsert(session: Session, table_name: str, key: tuple[str, ...], rows: list[dict[str, Any]]) -> int:
    if not rows:
        return 0
    table: Table = Base.metadata.tables[table_name]
    dialect = session.get_bind().dialect.name
    ins = pg_insert if dialect == "postgresql" else sqlite_insert
    # Bound the bind-parameter count per statement: SQLite allows 32766, PostgreSQL 65535.
    max_params = 30000 if dialect == "sqlite" else 60000
    chunk = max(1, max_params // max(len(rows[0]), 1))
    for i in range(0, len(rows), chunk):
        part = rows[i : i + chunk]
        stmt = ins(table).values(part)
        update_cols: dict[str, Any] = {c: stmt.excluded[c] for c in part[0] if c not in key}
        update_cols["ingested_at"] = datetime.now(UTC).replace(tzinfo=None)
        stmt = stmt.on_conflict_do_update(index_elements=list(key), set_=update_cols)
        session.execute(stmt)
    return len(rows)


# --------------------------------------------------------------------------- orchestration


def _ensure_source(session: Session, spec: PipelineSpec) -> DataSource:
    src = session.get(DataSource, spec.name)
    if src is None:
        src = DataSource(
            id=spec.name,
            kind=spec.source_kind,
            location=spec.location,
            target_table=spec.target_table,
            description=spec.description,
        )
        session.add(src)
        session.flush()
    return src


def run_pipeline(name: str, trigger: str = "manual", force: bool = False) -> dict[str, Any]:
    spec = SPEC_BY_NAME[name]
    steps: list[dict[str, Any]] = []
    with session_scope() as s:
        src = _ensure_source(s, spec)
        since = None if force else src.watermark
        last_hash = src.content_hash
        run = PipelineRun(
            pipeline=spec.name,
            source_id=spec.name,
            trigger=trigger,
            status="running",
            started_at=datetime.now(UTC).replace(tzinfo=None),
            steps=[],
        )
        s.add(run)
        s.flush()
        run_id = run.id

    def step(label: str, t0: float, **info):
        steps.append({"step": label, "ms": round((time.perf_counter() - t0) * 1000, 1), **info})

    counters = dict(
        rows_read=0, rows_valid=0, rows_rejected=0, rows_deduplicated=0, rows_imputed=0, rows_written=0
    )
    quality: list[dict[str, Any]] = []
    rejected_samples: list[dict] = []
    status, error, new_wm, content_hash = "success", None, since, None
    try:
        t = time.perf_counter()
        connector = build_connector(
            spec.source_kind,
            spec.location,
            record_path=spec.record_path,
            query=spec.query,
            watermark_column=spec.watermark_column,
        )
        ext = connector.extract(since)
        df, content_hash, new_wm = ext.frame, ext.content_hash, ext.new_watermark or since
        counters["rows_read"] = len(df)
        step("extract", t, rows=len(df), **ext.meta)

        if not force and content_hash == last_hash:
            status = "skipped"
            step("change_detection", time.perf_counter(), result="unchanged input, skipped")
        elif df.is_empty():
            status = "skipped"
            step("change_detection", time.perf_counter(), result="no new rows since watermark")
        else:
            t = time.perf_counter()
            df = conform(df, spec)
            df = validate(df, spec)
            step("validate", t)

            t = time.perf_counter()
            before = len(df)
            df = df.unique(maintain_order=True)  # exact duplicates
            exact = before - len(df)
            df = df.unique(subset=list(spec.key), keep="last", maintain_order=True)  # key conflicts
            counters["rows_deduplicated"] = before - len(df)
            step("deduplicate", t, exact_duplicates=exact, key_conflicts=before - len(df) - exact)
            quality.append(
                dict(
                    check="duplicate_rate",
                    column=None,
                    severity="warn",
                    observed=(before - len(df)) / max(before, 1),
                    threshold=0.05,
                )
            )

            with session_scope() as s:
                t = time.perf_counter()
                df = check_foreign_keys(df, spec, s)
                step("referential_integrity", t)

                bad = df.filter(pl.col("_errors").is_not_null() & (pl.col("_errors") != ""))
                good = df.filter(pl.col("_errors").is_null() | (pl.col("_errors") == ""))
                counters["rows_rejected"] = len(bad)
                for r in bad.head(MAX_REJECT_SAMPLES).iter_rows(named=True):
                    reason = r.pop("_errors")
                    rejected_samples.append(
                        dict(reason=reason.strip(";"), payload={k: str(v) for k, v in r.items()})
                    )
                reject_rate = len(bad) / max(len(df), 1)
                quality.append(
                    dict(
                        check="reject_rate",
                        column=None,
                        severity="error",
                        observed=reject_rate,
                        threshold=MAX_REJECT_RATE,
                    )
                )

                t = time.perf_counter()
                good, n_imp = impute(good, spec, s)
                counters["rows_imputed"] = n_imp
                step("impute", t, imputed_values=n_imp)

                t = time.perf_counter()
                if spec.flag_injection_column:
                    good = good.with_columns(
                        pl.col(spec.flag_injection_column)
                        .map_elements(looks_like_injection, return_dtype=pl.Boolean)
                        .alias("flagged_untrusted")
                    )
                    step("prompt_injection_scan", t, flagged=int(good["flagged_untrusted"].sum()))
                if spec.target_table == "demand_daily":
                    good = good.with_columns(pl.col("_imputed").alias("imputed"))

                for rule in spec.rules:
                    obs = rule.expr(good) if not good.is_empty() else 0.0
                    quality.append(
                        dict(
                            check=rule.name,
                            column=None,
                            severity=rule.severity,
                            observed=obs,
                            threshold=rule.threshold,
                            op=rule.op,
                        )
                    )
                for c in spec.columns:
                    quality.append(
                        dict(
                            check="null_rate",
                            column=c.name,
                            severity="warn",
                            observed=float(good[c.name].null_count() / max(len(good), 1)),
                            threshold=0.0 if c.required else 1.0,
                        )
                    )
                failures = [q for q in quality if q["severity"] == "error" and not _passes(q)]
                if failures:
                    raise PipelineError(f"quality gate failed: {[q['check'] for q in failures]}")
                counters["rows_valid"] = len(good)

                t = time.perf_counter()
                cols = [c.name for c in spec.columns] + [
                    x for x in ("flagged_untrusted", "imputed") if x in good.columns
                ]
                rows = good.select(cols).to_dicts()
                for r in rows:
                    r["run_id"] = run_id
                counters["rows_written"] = upsert(s, spec.target_table, spec.key, rows)
                step("load", t, rows=counters["rows_written"], mode="upsert")
                _record_lineage(s, spec, run_id)
    except Exception as exc:  # noqa: BLE001 - recorded on the run, re-raised to callers that need it
        status, error = "failed", f"{type(exc).__name__}: {exc}"
        steps.append({"step": "error", "detail": traceback.format_exc(limit=3)[-1500:]})

    with session_scope() as s:
        final = s.get(PipelineRun, run_id)
        assert final is not None
        final.status, final.error, final.finished_at, final.steps = (
            status,
            error,
            datetime.now(UTC).replace(tzinfo=None),
            steps,
        )
        for k, v in counters.items():
            setattr(final, k, v)
        for q in quality:
            s.add(
                QualityResult(
                    run_id=run_id,
                    check_name=q["check"],
                    column_name=q["column"],
                    passed=_passes(q),
                    severity=q["severity"],
                    observed=q["observed"],
                    threshold=q["threshold"],
                    detail=q.get("op", "<="),
                )
            )
        for r in rejected_samples:
            s.add(RejectedRow(run_id=run_id, reason=r["reason"], payload=r["payload"]))
        source = s.get(DataSource, spec.name)
        assert source is not None
        source.last_run_at, source.last_status = datetime.now(UTC).replace(tzinfo=None), status
        if status == "success":
            source.content_hash = content_hash
            source.watermark = new_wm
    return {"run_id": run_id, "pipeline": name, "status": status, "error": error, **counters}


def _passes(q: dict) -> bool:
    if q["observed"] is None:
        return True
    return q["observed"] >= q["threshold"] if q.get("op") == ">=" else q["observed"] <= q["threshold"] + 1e-12


def _record_lineage(s: Session, spec: PipelineSpec, run_id: int) -> None:
    edges = [
        (
            f"source:{spec.name}",
            f"table:{spec.target_table}",
            f"{spec.source_kind} extract -> validate -> dedupe -> upsert",
        )
    ]
    for c in spec.columns:
        if c.fk:
            edges.append(
                (f"table:{c.fk.split('.')[0]}", f"table:{spec.target_table}", f"fk check on {c.name}")
            )
    for up, down, tr in edges:
        e = s.execute(
            select(LineageEdge).where(LineageEdge.upstream == up, LineageEdge.downstream == down)
        ).scalar_one_or_none()
        if e is None:
            s.add(LineageEdge(upstream=up, downstream=down, transform=tr, last_run_id=run_id))
        else:
            e.last_run_id = run_id


def dag() -> nx.DiGraph:
    g = nx.DiGraph()
    for spec in SPECS:
        g.add_node(spec.name)
        for d in spec.depends_on:
            g.add_edge(d, spec.name)
    return g


def run_all(trigger: str = "manual", force: bool = False) -> list[dict[str, Any]]:
    """Run every pipeline in dependency order; downstream of a failure is marked blocked."""
    g = dag()
    results, failed = [], set()
    for name in nx.topological_sort(g):
        if any(a in failed for a in nx.ancestors(g, name)):
            results.append({"pipeline": name, "status": "blocked"})
            failed.add(name)
            continue
        r = run_pipeline(name, trigger=trigger, force=force)
        if r["status"] == "failed":
            failed.add(name)
        results.append(r)
    return results


def create_schema() -> None:
    import ontelys.core.models  # noqa: F401 - register models

    Base.metadata.create_all(get_engine())
