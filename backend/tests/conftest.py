"""Shared fixtures: one small synthetic world, ingested and trained once per test session.

Everything runs against a temporary SQLite database and temporary data/artifact folders, so the
developer's local database is never touched.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

TOKEN = "test-operator-token-not-a-secret"


@pytest.fixture(scope="session")
def world(tmp_path_factory: pytest.TempPathFactory) -> dict:
    root: Path = tmp_path_factory.mktemp("ontelys")
    os.environ.update(
        {
            # ONTELYS_TEST_DATABASE_URL runs the whole suite on another engine (CI uses an empty
            # PostgreSQL database); default is a throwaway SQLite file.
            "ONTELYS_DATABASE_URL": os.environ.get("ONTELYS_TEST_DATABASE_URL")
            or f"sqlite:///{(root / 'test.db').as_posix()}",
            "ONTELYS_DATA_DIR": str(root / "raw"),
            "ONTELYS_ARTIFACTS_DIR": str(root / "artifacts"),
            "ONTELYS_DATASET_SCALE": "small",
            "ONTELYS_OPERATOR_TOKEN": TOKEN,
            "ONTELYS_RATE_LIMIT_PER_MINUTE": "100000",
            "ONTELYS_ASSISTANT_RATE_LIMIT_PER_MINUTE": "100000",
            "ONTELYS_LLM_PROVIDER": "deterministic",
        }
    )
    from ontelys.core.db import reset_caches

    reset_caches()
    from ontelys.data.synthetic import generate
    from ontelys.ml.registry import train_all
    from ontelys.pipelines.engine import create_schema, run_all

    t = time.perf_counter()
    summary = generate(root / "raw", scale="small", seed=42)
    create_schema()
    ingest = run_all(trigger="test")
    trained = train_all()
    return {
        "root": root,
        "summary": summary,
        "ingest": ingest,
        "trained": trained,
        "seconds": time.perf_counter() - t,
    }


@pytest.fixture(scope="session")
def client(world):
    from fastapi.testclient import TestClient

    from ontelys.main import create_app

    with TestClient(create_app()) as c:
        yield c


@pytest.fixture()
def op_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {TOKEN}"}
