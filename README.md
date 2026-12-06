# ONTELYS

**Open-source decision intelligence for operations** — ingest messy operational data, model it as an
ontology of real-world objects, predict what will go wrong, simulate what-if scenarios, optimise the
response, and route every consequential action through human approval.

The demo use case is a **global supply chain** (24 suppliers, 8 warehouses, 36 products, 80 customers,
two years of history). **All data is synthetic**, produced by a reproducible simulator; no real
company, supplier or person is represented. The UI shows a permanent `SYNTHETIC DATA` badge.

> ONTELYS is inspired by the *category* of platforms such as Palantir Foundry/AIP (ontology + pipelines +
> models + decisions). It shares no code, branding or interface with them and is not affiliated.

![Executive overview](docs/screenshots/01-executive-overview.png)

---

## What it answers

| Business question | Where | How |
|---|---|---|
| Which suppliers are most likely to cause disruption, and why? | Risk center | Transparent 7-component scorecard, per-component points |
| Which shipments will be late? | Operations | Calibrated LightGBM classifier + per-shipment SHAP drivers |
| What demand should each warehouse expect over the next 4 weeks? | Forecasting lab | Direct multi-horizon LightGBM + conformalised 80% intervals |
| Where is stock or cost behaving abnormally? | Operations / Risk | Isolation Forest vs robust-z baselines |
| What happens if supplier X fails for 3 weeks? | Scenario simulator | Monte Carlo with common random numbers |
| How should stock be rebalanced / suppliers re-allocated? | Optimization | OR-Tools LP (GLOP) and MIP (SCIP), with baselines and infeasibility diagnostics |
| What should we do, and who approves it? | AI assistant → Decisions | Tool-calling assistant, grounding check, human approval queue, audit log |

## Screenshots

All screenshots are of the real application running via `docker compose` on PostgreSQL
(`frontend/scripts/screenshots.mjs` regenerates them).

| | |
|---|---|
| ![Pipelines](docs/screenshots/02-pipelines.png) Pipelines: DAG, runs, quality, lineage | ![Graph](docs/screenshots/04-knowledge-graph.png) Knowledge graph |
| ![Risk](docs/screenshots/05-risk-center.png) Explainable supplier risk | ![Forecast](docs/screenshots/06-forecasting.png) Forecast vs baselines |
| ![Simulator](docs/screenshots/07-simulator.png) Monte Carlo what-if | ![Assistant](docs/screenshots/09-assistant.png) Grounded assistant with tool trace |
| ![Optimization](docs/screenshots/08-optimization.png) Optimisation | ![Models](docs/screenshots/10-models.png) Model registry and cards |

## Architecture

A **modular monolith**: one FastAPI process with strictly separated packages, one relational database,
and a statically exported Next.js front end. See [ADR 0001](docs/adr/0001-modular-monolith.md).

```mermaid
flowchart LR
  subgraph Sources["Raw sources (synthetic)"]
    CSV[ERP CSV] --- JSON[CRM / TMS JSON] --- SQL[(Legacy WMS SQLite)] --- REST[Disruption feed REST]
  end
  Sources --> P[pipelines<br/>connectors · validation · dedup · imputation · quality · lineage]
  P --> DB[(PostgreSQL / SQLite<br/>canonical tables)]
  DB --> O[ontology<br/>typed objects · links · metrics · actions · graph]
  DB --> ML[ml<br/>forecast · delay · anomaly · risk · registry]
  O --> SIM[simulation<br/>Monte Carlo]
  ML --> SIM
  O --> OPT[optimization<br/>OR-Tools LP / MIP]
  ML --> OPT
  SIM & OPT & O & ML --> AS[assistant<br/>typed tools · grounding]
  AS --> DEC[decisions<br/>approval queue · audit]
  API[FastAPI /api] --- O & ML & SIM & OPT & AS & DEC & P
  WEB[Next.js static UI] -->|HTTPS + optional Bearer token| API
```

| Layer | Technology |
|---|---|
| API | Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic |
| Data | Polars (pipelines), Pandas, PostgreSQL 17 (SQLite for zero-setup dev) |
| ML | scikit-learn, LightGBM, SHAP-style contributions (LightGBM `pred_contrib`) |
| Graph / OR | NetworkX, Google OR-Tools (GLOP, SCIP) |
| Front end | Next.js 16 (static export), React 19, TypeScript, Tailwind 4, ECharts 6 |
| Quality | Pytest, Playwright, Ruff, mypy, ESLint, pip-audit, npm audit, GitHub Actions |
| Run | Docker, Docker Compose, nginx |

## Quick start

### Docker (full stack on PostgreSQL)

```bash
cp .env.example .env          # optional: set ONTELYS_OPERATOR_TOKEN to enable write actions
docker compose up --build
# web  http://localhost:3078   api  http://localhost:8078/api/docs
```

The API container bootstraps itself on first start (generate synthetic data → migrate → ingest →
train, ~2 minutes at demo scale) and is idempotent on restart. Ports bind to `127.0.0.1` only and are
configurable (`ONTELYS_WEB_PORT`, `ONTELYS_API_PORT`, `ONTELYS_DB_PORT`).

### Local development (SQLite, no Docker)

```bash
cd backend
uv sync                                   # Python 3.12
uv run python -m ontelys.cli bootstrap    # data + schema + ingestion + training
uv run uvicorn ontelys.main:app --reload --port 8000

cd ../frontend
npm ci && npm run dev                     # http://localhost:3000
```

### Tests

```bash
cd backend && uv run pytest               # fast suite (small synthetic world, ~1 min)
uv run pytest -m slow                     # ML quality on an unseen seed at demo scale
ONTELYS_TEST_DATABASE_URL=postgresql+psycopg://... uv run pytest   # same suite on PostgreSQL
cd ../frontend && npx playwright test     # e2e smoke (needs a running API)
```

## Verified results

Measured on the demo world (seed 42, as-of 2026-11-30) from the Docker/PostgreSQL stack on
2026-12-05. These are results on **synthetic data**; they demonstrate method and honesty of
evaluation, not real-world performance. Every number below is visible in the Model monitoring page
and stored in the model registry.

**Shipment delay (P(late > 1 day)), temporal hold-out of 1,249 shipments, base rate 30.3%**

| Model | ROC-AUC | PR-AUC | Brier |
|---|---|---|---|
| LightGBM + isotonic calibration (deployed) | 0.691 | 0.506 | 0.186 |
| Logistic regression (baseline) | **0.712** | **0.577** | **0.184** |
| Supplier historical late rate (baseline) | 0.634 | 0.421 | — |
| Prevalence | — | 0.303 | — |

The simpler logistic regression beats LightGBM on this data. This is reported as-is in the UI;
LightGBM is kept as the served model only because it provides per-shipment contributions used by the
Operations page. Replacing it is the first item on the roadmap.

**Weekly demand forecast (288 series, last 12 weeks held out, horizons 1–4)**

| Model | MAE | WAPE | MASE |
|---|---|---|---|
| LightGBM direct multi-horizon | **13.5** | **6.9%** | **0.95** |
| Naive (last week) | 19.8 | 10.1% | 1.40 |
| 4-week moving average | 22.1 | 11.4% | 1.57 |
| Seasonal naive | 27.9 | 14.3% | 1.97 |

Empirical coverage of the nominal 80% prediction interval on the test window: **78.3%**.

**Anomaly detection** (scored against the generator's injected anomalies, never used for fitting)

| Detector | Precision | Recall |
|---|---|---|
| Costs — Isolation Forest | 1.00 | 0.60 |
| Costs — robust z-score baseline | 1.00 | 0.60 |
| Inventory — Isolation Forest | 0.44 | 0.69 |
| Inventory — robust z-score baseline | **0.60** | **0.93** |

The robust-z baseline wins on inventory. Both are shown; see [LEARN.md](docs/LEARN.md#anomalies).

**Supplier risk scorecard** — Spearman ρ against the generator's latent unreliability (24 suppliers):
composite score 0.49 (p = 0.014); likelihood sub-score 0.75; baseline "180-day late rate only" 0.75.
The composite deliberately also weights *impact* (concentration, exposure, disruptions), which the
ground truth does not measure.

**Optimisation (examples from the same run)**

* Redistribution LP, 14-day horizon (341 variables, solved in ~0.1 s): total cost **13,577** vs
  129,516 doing nothing and 13,925 for a greedy nearest-surplus heuristic (−2.5% vs greedy);
  service level 96.9% → 99.4%.
* Supplier allocation MIP, 4 weeks (506 variables, ~0.4 s): purchase + transport 1.275 M vs 1.294 M
  for the incumbent "100% primary supplier" policy, expected late units 8,074 vs 8,296. The MIP
  enforces a diversification cap that the incumbent does not, and leaves 70 units unmet as a result —
  the comparison is shown in full rather than as a single "savings" number.
* Infeasible targets (e.g. 99.5% service level under a tight budget) return a diagnosis of which
  constraint binds instead of a silent failure.

**Simulation** — "SUP-012 unavailable for 28 days", 400 paired runs: expected additional cost
13,344 (95% CI of the mean 11,949–14,740); the optimiser's mitigation plan helps in 70% of runs.

**Tests (executed 2026-12-05):** backend 104 passed on SQLite and 104 on PostgreSQL 17; 3 slow evaluation tests passed;
17 Playwright smoke tests passed against the Docker/PostgreSQL stack; ruff, ruff format, mypy,
ESLint, `tsc`, pip-audit and `npm audit --omit=dev` clean.

## Security model

* **Read-only by default.** Anyone can browse and run analyses (simulations, optimisations are
  computations, not writes). Pipelines, retraining and approving/rejecting decisions require the
  operator bearer token; if `ONTELYS_OPERATOR_TOKEN` is unset, write actions are disabled entirely.
* **Assistant cannot act.** It only calls typed, schema-validated tools (no SQL, no shell, no HTTP).
  The most it can do is *propose* a decision, which then waits for a human. Tool outputs containing
  free text from external sources are wrapped as untrusted data; a planted prompt-injection string
  in the synthetic disruption feed is flagged at ingestion and tested.
* **Grounding check.** Every number in an assistant answer is matched against the tool outputs of
  that turn; unmatched numbers are shown to the user as unverified.
* Input validation (Pydantic with ID patterns and bounds), per-IP rate limiting, CORS allow-list,
  security headers, audit log of every write, secrets only via environment variables.
* **Limitations** (not hidden): a single shared operator token rather than user accounts; in-memory
  rate limiting (per process); no SSO, no row-level permissions. This is a demonstrator, not a
  certified or production-hardened system.

## Documentation

* [docs/LEARN.md](docs/LEARN.md) — the concepts and the maths behind each module, written to teach.
* [docs/PROJECT_MAP.md](docs/PROJECT_MAP.md) — where everything lives and how a request flows.
* [docs/PROGRESS.md](docs/PROGRESS.md) — what is done, verified, and what is left.
* [docs/adr/](docs/adr/) — architecture decision records.
* API reference: OpenAPI at `/api/docs` on any running instance.

## Deployment

**Live demo:** <https://ontelys.vercel.app> (API: <https://ontelys-api.onrender.com/api/docs>).

* Front end: static export on Vercel (Hobby). API: the Docker image on Render's free tier, with the
  synthetic world, pipelines and models **built into the image** as a SQLite file
  (see [ADR 0006](docs/adr/0006-free-tier-deployment.md) for why not a managed PostgreSQL).
* The public instance is **read-only** (no operator token): you can browse, simulate, optimise and ask
  the assistant, but not run pipelines, retrain or approve decisions. Run history is reset whenever
  the instance restarts.
* Free instances sleep after ~15 minutes without traffic; the first request then takes ~15–50 s and
  the UI shows a "waking up" message. Simulations are capped at 400 runs on this instance.
* Models in the public image are trained single-threaded, so their metrics differ slightly from the
  table above (e.g. delay ROC-AUC 0.694); the Model monitoring page shows the deployed values.

## Roadmap

1. Serve the logistic-regression delay model (better on every metric) and keep LightGBM for explanations only.
2. Inventory anomaly detector that beats the robust-z baseline on an unseen seed, or retire it.
3. User accounts with roles instead of a single operator token; persistent rate limiting.
4. A writable public instance with persistent storage and a nightly ingestion job.
5. Connectors for real public datasets (e.g. port congestion indices) behind the same pipeline specs.

## License

[MIT](LICENSE)
