"""The Alembic history must build exactly the schema declared by the ORM models."""

import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]


def _alembic(args: list[str], url: str) -> subprocess.CompletedProcess:
    import os

    env = {**os.environ, "ONTELYS_DATABASE_URL": url}
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env, capture_output=True, text=True
    )


def test_upgrade_check_downgrade(tmp_path):
    url = f"sqlite:///{(tmp_path / 'mig.db').as_posix()}"
    up = _alembic(["upgrade", "head"], url)
    assert up.returncode == 0, up.stderr
    check = _alembic(["check"], url)
    assert check.returncode == 0, check.stdout + check.stderr  # models and migrations agree
    down = _alembic(["downgrade", "base"], url)
    assert down.returncode == 0, down.stderr
