# PROGRESS

Status as of **2026-12-05**. "Verified" means executed and observed, not assumed.

## Done

| Area | State | Verified by |
|---|---|---|
| Synthetic world (demo + small scales, seeded, ground truth, planted defects) | done | `test_synthetic.py` |
| Ingestion: CSV/JSON/SQL/REST connectors, validation, rejects, dedup, imputation, incremental watermarks, quality rules, lineage, DAG blocking | done | `test_pipelines.py`; Pipelines page |
| Ontology: 7 object types, links, metrics, actions, search, graph, paths, centrality, supplier impact | done | `test_ontology.py`; Ontology & Graph pages |
| ML: delay classifier (calibrated), demand forecast (4 horizons, conformal intervals), anomaly detectors, supplier risk scorecard, registry with baselines | done | `test_ml.py`; slow `test_evaluation.py` on seed 7 |
| Monte Carlo simulator (CRN, CI vs P5–P95, mitigation arm) | done | `test_simulation.py`; Simulator page |
| Optimisation: redistribution LP, allocation MIP, baselines, infeasibility diagnosis, shadow prices | done | `test_optimization.py`; Optimization page |
| Assistant: typed tools, permissions, grounding check, untrusted-data wrapping, proposals → approval | done | `test_assistant.py`; Assistant page |
| Decisions + audit log, operator token, rate limiting, CORS, security headers, input bounds | done | `test_api.py` |
| Front end: 15 routes incl. guided demo, error boundary, API-unreachable handling | done | Playwright smoke (17 tests) |
| Alembic migrations (+ stamping of pre-migration databases) | done | `test_migrations.py`; Docker run |
| Docker Compose (PostgreSQL, API, nginx web) | done | stack started and tested locally |
| CI workflow | done | GitHub Actions run 47489290685: all 5 jobs green (backend, PostgreSQL, slow evaluation, frontend, Playwright e2e) |
| Scheduled ingestion workflow | written | skipped until a deployed API URL and token are configured |
| Documentation: README, LEARN, PROJECT_MAP, ADRs, screenshots | done | — |

## Verification log (2026-12-05)

* `pytest` (SQLite): 104 passed, 3 slow deselected.
* `pytest -m slow` (demo scale, unseen seed 7): 3 passed.
* `pytest` with `ONTELYS_TEST_DATABASE_URL` on PostgreSQL 17: 104 passed (after the fixes below).
* Playwright: 17 passed against the Docker/PostgreSQL stack; 17 passed against a small-scale SQLite
  API (the CI e2e configuration reproduced locally).
* ruff check, ruff format --check, mypy (37 files), ESLint, `tsc --noEmit`: clean.
* pip-audit: no known vulnerabilities. `npm audit --omit=dev`: 0 vulnerabilities.

## Bugs found by verification (and fixed)

* PostgreSQL bind-parameter limit exceeded by 5,000-row upsert chunks on wide tables → chunk size
  now derived from the column count. Bootstrap now aborts when a pipeline fails or is blocked.
* `LIKE` on a JSON column (entity event timeline) failed on PostgreSQL → `CAST(payload AS TEXT)`.
* Boolean compared with `1` in a test query failed on PostgreSQL → `= TRUE`.
* Optimisation run history showed `[object Object]` for parameters on PostgreSQL (JSON returned as an
  object rather than text) → readable `key=value` summary for both shapes.
* React lint (React Compiler rules): state set synchronously inside effects, ref written during
  render → derived state / render-time adjustment.
* Earlier (see git history): truncated mitigation plan, stale data rendered after tab switch, effect
  cleanup returning a Promise, synthetic manifest missing its "synthetic" flag.

## Known gaps / honest limitations

* Delay model: logistic regression outperforms the served LightGBM model on all metrics.
* Inventory anomalies: robust z-score baseline outperforms Isolation Forest.
* Allocation MIP leaves 70 units unmet under its diversification cap where the incumbent policy
  (which ignores that cap) leaves none; presented side by side, not as a "saving".
* Single shared operator token; in-memory per-process rate limiting; no user accounts or SSO.
* The deterministic assistant only understands a fixed set of question shapes; the Claude provider
  is implemented but was not exercised in this verification run (no API key used; no cost incurred).
* DuckDB was listed in the original stack but was not needed; the unused dependency was removed.
* Not deployed publicly yet.

## Next steps

1. ~~Create the GitHub repository and confirm CI is green~~ — done 2026-12-05 (the first run failed on
   import ordering and a uv cache lock held by the background API; both fixed).
2. Deploy on free tiers following ADR 0006, measure memory at bootstrap, verify the public URL.
3. Roadmap items in the README.
