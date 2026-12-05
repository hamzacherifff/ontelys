"""Command-line entry point: ``python -m ontelys.cli <command>``."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from ontelys.core.config import get_settings


def cmd_generate(args) -> None:
    from ontelys.data.synthetic import generate

    s = get_settings()
    summary = generate(s.data_dir, scale=args.scale or s.dataset_scale, seed=s.seed)
    print(json.dumps(summary.__dict__, indent=1))


def cmd_init_db(_args) -> None:
    """Bring the schema to the latest Alembic revision.

    A database created earlier with ``metadata.create_all`` (no ``alembic_version`` table) is stamped
    at head instead of migrated, so re-running bootstrap on an old demo database stays safe."""
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import inspect

    from ontelys.core.db import get_engine

    backend = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend / "migrations"))
    tables = set(inspect(get_engine()).get_table_names())
    if tables and "alembic_version" not in tables:
        command.stamp(cfg, "head")
    else:
        command.upgrade(cfg, "head")
    print("schema ready")


def cmd_ingest(args) -> list[str]:
    """Run all pipelines; returns the names of pipelines that failed."""
    from ontelys.pipelines.engine import run_all

    results = run_all(trigger="manual", force=args.force)
    for r in results:
        print(
            f"{r['pipeline']:<22} {r['status']:<8} read={r.get('rows_read', 0):>7} "
            f"written={r.get('rows_written', 0):>7} rejected={r.get('rows_rejected', 0):>4} "
            f"dedup={r.get('rows_deduplicated', 0):>4} imputed={r.get('rows_imputed', 0):>4} "
            f"{r.get('error') or ''}"
        )
    return [r["pipeline"] for r in results if r["status"] in ("failed", "blocked")]


def cmd_train(_args) -> None:
    from ontelys.ml.registry import train_all

    for name, res in train_all().items():
        print(name, json.dumps(res, default=str)[:400])


def cmd_bootstrap(args) -> None:
    """Generate data (if absent), create schema, ingest, train. Safe to re-run."""
    t = time.perf_counter()
    s = get_settings()
    if args.regenerate or not (s.data_dir / "MANIFEST.json").exists():
        cmd_generate(args)
    cmd_init_db(args)
    failed = cmd_ingest(args)
    if failed:
        raise SystemExit(f"bootstrap aborted: pipelines failed: {', '.join(failed)} (see pipeline run log)")
    if not args.skip_train:
        cmd_train(args)
    print(f"bootstrap finished in {time.perf_counter() - t:.1f}s")


def main() -> None:
    p = argparse.ArgumentParser(prog="ontelys")
    sub = p.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate")
    g.add_argument("--scale", choices=["demo", "small"])
    sub.add_parser("init-db")
    i = sub.add_parser("ingest")
    i.add_argument("--force", action="store_true")
    sub.add_parser("train")
    b = sub.add_parser("bootstrap")
    b.add_argument("--scale", choices=["demo", "small"])
    b.add_argument("--force", action="store_true")
    b.add_argument("--regenerate", action="store_true")
    b.add_argument("--skip-train", action="store_true")
    args = p.parse_args()
    {
        "generate": cmd_generate,
        "init-db": cmd_init_db,
        "ingest": cmd_ingest,
        "train": cmd_train,
        "bootstrap": cmd_bootstrap,
    }[args.cmd](args)


if __name__ == "__main__":
    main()
