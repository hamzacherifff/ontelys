"""Application settings, loaded from environment variables (prefix ONTELYS_)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ONTELYS_", env_file=".env", extra="ignore")

    env: str = "development"
    # SQLite is the zero-setup default; Docker Compose and production use PostgreSQL.
    database_url: str = f"sqlite:///{(REPO_ROOT / 'ontelys.db').as_posix()}"
    data_dir: Path = REPO_ROOT / "data" / "raw"
    artifacts_dir: Path = REPO_ROOT / "artifacts"
    seed: int = 42
    # Scale of the synthetic world. "small" is used by tests; "demo" by the public demo.
    dataset_scale: str = "demo"

    # Security
    operator_token: SecretStr | None = None  # required for write actions; unset => writes disabled
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])
    rate_limit_per_minute: int = 120
    assistant_rate_limit_per_minute: int = 20
    # Only honour X-Forwarded-For when the app sits behind a proxy you control (PaaS load balancer).
    trust_proxy_headers: bool = False
    # Upper bound on Monte Carlo runs per request. Memory grows with runs; a 512 MB free instance
    # serves 400 runs with mitigation at a measured peak of ~475 MiB, so the public demo sets 400.
    max_simulation_runs: int = 3000

    # Assistant / LLM provider
    llm_provider: str = "deterministic"  # deterministic | anthropic
    anthropic_api_key: SecretStr | None = None  # or any credential the Anthropic SDK resolves itself
    anthropic_model: str = "claude-opus-5-5"

    # Scheduler (in-process). Disabled by default; on free tiers use an external cron instead.
    scheduler_enabled: bool = False
    scheduler_interval_minutes: int = 60


@lru_cache
def get_settings() -> Settings:
    return Settings()
