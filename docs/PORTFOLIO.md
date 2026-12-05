# Portfolio presentation

## One-paragraph pitch
ONTELYS is an open-source decision-intelligence platform I designed and built end to end. It turns
messy operational data (CSV, JSON, SQL and REST sources with planted defects) into an ontology of
suppliers, warehouses, products and shipments; predicts delays and demand with leakage-safe ML;
simulates disruptions with Monte Carlo; optimises the response with OR-Tools; and lets an assistant
explain it all with grounded, cited numbers — while every consequential action waits for human
approval. The demo runs on a synthetic global supply chain and is fully reproducible.

## CV bullets (each backed by a verified result in README/PROGRESS)
* Built a full-stack decision-intelligence platform (FastAPI, PostgreSQL, Next.js/TypeScript) — ~8k
  lines of Python and ~3k of TypeScript, 15 UI workspaces, 40+ REST endpoints, Docker Compose stack.
* Designed declarative ingestion pipelines (validation, deduplication, imputation, incremental
  watermarks, quality rules, lineage): 14 pipelines over CSV, JSON, SQL and REST sources, rejected rows kept for audit.
* Trained leakage-safe models with temporal splits and point-in-time features; demand forecast
  reaches 6.9% WAPE vs 10.1% for the naive baseline (MASE 0.95) with 78% empirical coverage of
  an 80% interval — on synthetic data, re-checked on an unseen seed.
* Reported baselines honestly: documented where logistic regression beat LightGBM and where a robust
  z-score beat Isolation Forest.
* Formulated inventory redistribution (LP) and supplier allocation (MIP) in OR-Tools with baselines,
  shadow prices and infeasibility diagnosis; LP cuts the 14-day cost from 129.5k (no action) to 13.6k.
* Built a Monte Carlo simulator with common random numbers, separating outcome spread (P5–P95) from
  the confidence interval of the mean.
* Implemented a tool-calling AI assistant with typed permissions, prompt-injection handling, a
  numeric grounding check and a human-approval queue with audit logging.
* Set up quality gates: 104 pytest tests (+ ML evaluation tests), 17 Playwright tests, Ruff, mypy,
  ESLint, dependency audits and Alembic migrations; running the full suite on PostgreSQL as well as
  SQLite surfaced three dialect bugs that were then fixed.

## Talking points for interviews
* Why the scorecard is transparent instead of a black-box risk model, and how it was validated.
* Why testing on PostgreSQL mattered (three bugs SQLite hid).
* Why the assistant is never the source of numbers.
* What I would change at scale (ADR 0001/0003 consequences).
