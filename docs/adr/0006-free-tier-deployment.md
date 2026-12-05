# ADR 0006 — Free-tier deployment layout

**Status:** proposed (not yet deployed) · 2026-12-05

## Decision (proposed)
* Front end: static export (no server needed) on a free static host.
* API: the backend Docker image on a free container host; the image bootstraps itself idempotently.
* Database: a free managed PostgreSQL instance.
* Scheduling: GitHub Actions cron calls the ingestion endpoint with the operator token stored as a
  repository secret (`scheduled-ingest.yml`), instead of an always-on worker.

## Risks to verify before choosing providers
* Memory: bootstrap at demo scale trains LightGBM models; peak memory on small free instances must be
  measured. Fallback: bootstrap at `small` scale, or train in CI and ship artefacts.
* Cold starts: free instances sleep; the UI already shows a "waking up, retry" message.
* No paid services are used without explicit approval.
