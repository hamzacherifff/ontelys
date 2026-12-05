# ADR 0001 — Modular monolith

**Status:** accepted · 2026-12-04

## Context
The platform spans ingestion, ontology, ML, simulation, optimisation, an assistant and governance.
It is built and operated by one person, must run on free hosting tiers, and must be easy to read.

## Decision
One FastAPI process and one database, with strict package boundaries (`pipelines`, `ontology`, `ml`,
`simulation`, `optimization`, `assistant`, `api`, `core`). Higher layers import lower ones, never the
reverse; the API layer is thin. The front end is a separate static export.

## Consequences
+ One deployable, one set of logs, transactions across modules, trivial local setup.
+ Boundaries make a later split (e.g. a separate training worker) mechanical.
− Long computations (training, large simulations) share the API process; they are bounded by input
  limits and result caching, and training runs at bootstrap or on an explicit operator call.
