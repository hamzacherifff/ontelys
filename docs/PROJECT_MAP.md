# PROJECT MAP

```
ontelys/
├── README.md                 overview, quick start, verified results, security model
├── LICENSE                   MIT
├── docker-compose.yml        PostgreSQL + API + web (ports bound to 127.0.0.1, configurable)
├── .env.example              every environment variable, no secrets
├── .github/workflows/
│   ├── ci.yml                lint, types, tests (SQLite + PostgreSQL), audits, build, Playwright
│   └── scheduled-ingest.yml  nightly call to a deployed API's ingestion endpoint (opt-in)
├── docs/
│   ├── LEARN.md              concepts and maths, module by module
│   ├── PROJECT_MAP.md        this file
│   ├── PROGRESS.md           status, verification log, known gaps
│   ├── adr/                  architecture decision records
│   └── screenshots/          real captures of the running app
├── backend/
│   ├── Dockerfile            non-root, healthcheck, idempotent bootstrap then uvicorn
│   ├── alembic.ini, migrations/   schema versions (URL injected from settings)
│   ├── pyproject.toml, uv.lock     pinned dependencies; ruff, mypy, pytest config
│   ├── tests/                pytest suite (see "Tests" below)
│   └── ontelys/
│       ├── main.py           FastAPI app: CORS, security headers, rate limit, routers
│       ├── cli.py            generate | init-db | ingest | train | bootstrap
│       ├── core/             config (env vars), db (engine/session), models (ORM, 27 tables),
│       │                     analytics (SQL→DataFrame helpers, as-of date), security (auth, audit)
│       ├── data/synthetic.py the reproducible synthetic world + ground truth for evaluation
│       ├── pipelines/        specs (declarative), connectors (CSV/JSON/SQL/REST), engine, mock feed
│       ├── ontology/         schema (object types, links, metrics, actions), service (queries, graph)
│       ├── ml/               delay, forecast, anomaly, risk, registry (train_all, versions)
│       ├── simulation/       Monte Carlo engine
│       ├── optimization/     state (shared inputs), redistribution (LP), allocation (MIP)
│       ├── assistant/        tools (typed registry), agent (providers, loop, grounding)
│       └── api/              routes_data (sources, pipelines, ontology, overview, system)
│                             routes_decide (ml, simulate, optimize, assistant, decisions, audit)
└── frontend/
    ├── Dockerfile, nginx.conf  static export served by nginx with security headers
    ├── app/                  one folder per page (15 routes, see below)
    ├── components/           Shell, ui primitives, Chart (ECharts), Dag, GraphView, forms, Markdown
    ├── lib/                  api client (useApi/useMutation, token), formatting, reference lists
    ├── e2e/                  Playwright smoke tests
    └── scripts/              flatten-segments (post-build fix), serve-static, screenshots
```

## Pages → API

| Page | Route | Main endpoints |
|---|---|---|
| Executive overview | `/` | `GET /api/overview`, `/api/risk/suppliers` |
| Guided demo | `/demo/` | overview, `/api/ontology/impact/{id}`, `POST /api/simulate`, `POST /api/optimize/redistribution` |
| Data sources | `/sources/` | `/api/sources`, `/api/mock/feeds/{name}` |
| Pipeline monitoring | `/pipelines/` | `/api/pipelines`, `/api/pipelines/runs[/{id}]`, `/api/quality`, `/api/lineage`, `POST /api/pipelines/run` |
| Ontology explorer | `/ontology/` | `/api/ontology/types`, `/objects/{type}`, `/entities/{id}`, `/entities/{id}/graph`, `/impact/{id}`, `/search` |
| Knowledge graph | `/graph/` | `/api/ontology/graph`, `/path`, `/critical` |
| Operations | `/operations/` | `/api/ml/shipments`, `/api/risk/inventory`, `/api/ml/anomalies` |
| Risk center | `/risk/` | `/api/risk/suppliers` |
| Forecasting lab | `/forecasting/` | `/api/ml/forecast`, `/api/ml/forecast/summary`, `/api/ml/models/demand_forecast` |
| Model monitoring | `/models/` | `/api/ml/models[/{name}]`, `POST /api/ml/train` |
| Scenario simulator | `/simulator/` | `POST /api/simulate`, `/api/simulate/runs[/{id}]`, `POST /api/decisions` |
| Optimization | `/optimization/` | `POST /api/optimize/redistribution`, `POST /api/optimize/allocation`, `/api/optimize/runs` |
| AI assistant | `/assistant/` | `POST /api/assistant/ask`, `/api/assistant/status` |
| Decisions | `/decisions/` | `/api/decisions`, `POST /api/decisions/{id}/approve|reject` |
| System health | `/system/` | `/api/system`, `/api/audit`, `/api/health/ready` |

Full schema: OpenAPI at `/api/docs`.

## Request flow example: "What if SUP-012 fails for 3 weeks?"

1. `app/assistant/page.tsx` → `POST /api/assistant/ask` (rate-limited, role = viewer or operator).
2. `assistant/agent.py` plans tool calls (deterministic planner or Claude).
3. Tools in `assistant/tools.py` call `ontology.service.get_entity`, `ontology.service.supplier_impact`
   and `simulation.engine.simulate` (+ `optimization.redistribution.solve` for mitigation).
4. The answer is rendered with `[T#]` citations; `agent.py` verifies every number against tool outputs.
5. If the user asks to *propose*, a `decisions` row is created with status `pending`; an operator
   approves it on `/decisions/`, which writes `audit_log`.

## Database (27 tables)

* **Canonical business data**: suppliers, warehouses, products, customers, supplier_products, routes,
  purchase_orders, shipments, demand_daily, customer_orders, inventory, inventory_snapshots,
  operational_costs, disruptions.
* **Data platform**: data_sources, pipeline_runs, quality_results, rejected_rows, lineage_edges.
* **Models & analysis**: model_versions, predictions, anomalies, supplier_risk_scores,
  optimization_runs, simulation_runs.
* **Governance**: decisions, audit_log.

## Tests

| File | Covers |
|---|---|
| `test_00_bootstrap.py` | the session fixture builds a complete small world |
| `test_synthetic.py` | determinism, manifest, synthetic labelling, planted defects |
| `test_pipelines.py` | validation, dedup, imputation, incremental loads, blocking on failure, injection flag |
| `test_ontology.py` | types, entities, links, graph, paths, impact |
| `test_ml.py` | leakage guards, temporal splits, registry, structural checks |
| `test_optimization.py` | budget, service level, infeasibility diagnosis, diversification, MOQ |
| `test_simulation.py` | reproducibility, common random numbers, sanity of outcomes |
| `test_assistant.py` | tool permissions, grounding, proposals stay pending, untrusted data |
| `test_api.py` | every GET endpoint, auth on writes, validation errors, rate limit |
| `test_migrations.py` | Alembic upgrade → `alembic check` → downgrade |
| `test_evaluation.py` (slow) | model quality on an unseen seed at demo scale |
| `frontend/e2e/smoke.spec.ts` | every page renders live data without errors; assistant; simulator |
