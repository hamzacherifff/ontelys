# ADR 0002 — PostgreSQL in deployment, SQLite for zero-setup development

**Status:** accepted · 2026-12-04, amended 2026-12-05

## Decision
SQLAlchemy 2 models and Alembic migrations target both engines. Docker Compose and CI use
PostgreSQL 17; local development and the fast test suite default to a SQLite file. Dialect-specific
code is limited to the upsert (`ON CONFLICT DO UPDATE` exists on both).

## Consequences
+ Anyone can clone and run without Docker.
− SQLite is permissive and hid three bugs (bind-parameter limit, `LIKE` on a JSON column, boolean
  compared with `1`). Amendment: the full pytest suite now also runs on PostgreSQL in CI
  (`ONTELYS_TEST_DATABASE_URL`), which is what found them.
