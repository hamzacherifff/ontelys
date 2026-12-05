# LEARN — how ONTELYS works, and why

This document explains the ideas behind each module so that someone new to decision intelligence can
read the code with a map. Each section names the file that implements it.

---

## 1. A synthetic world you can trust (`backend/ontelys/data/synthetic.py`)

Random independent tables would make every model look either useless or magical. The generator
instead **simulates the business day by day**: customers order, warehouses ship, an (s, Q)
replenishment policy raises purchase orders, suppliers ship them, carriers deliver late or on time.
Tables are therefore *causally consistent* — a stockout really follows a late inbound shipment.

Ground-truth mechanisms (the "physics" models are later asked to recover):

* **Demand** = Poisson(base × annual seasonality × weekday effect × trend × shocks).
* **Lateness** ~ Bernoulli(sigmoid(z)), where z grows with low latent supplier reliability, sea/long
  lanes, peak season, active disruptions and carrier quality. Delay length ~ Gamma.
* **Drift**: two suppliers degrade over time, so a good risk score must notice a *trend*.
* **Anomalies** are injected into costs and inventory counts and written to `_ground_truth/`, which is
  **never ingested** — it only exists to grade detectors.
* **Defects** are planted in the raw files: duplicates, missing prices, invalid rows, inconsistent case,
  a prompt-injection sentence inside a disruption description.

Everything is seeded (`ONTELYS_SEED`, default 42). Tests use the *small* world; the slow evaluation
tests regenerate the *demo* world with **a different seed (7)** so model quality is checked on data
the author never looked at while tuning.

## 2. Pipelines: from messy files to canonical tables (`pipelines/`)

A pipeline is declared, not coded: `specs.py` lists, per source, the target table, primary key,
column types, bounds, allowed values, foreign keys, imputation rule and quality rules. The engine
(`engine.py`) applies the same steps to every spec:

1. **Extract** through a connector (CSV, JSON, SQL, paginated REST) — `connectors.py`.
2. **Incremental load**: if the spec has a `watermark_column`, only rows newer than the last
   successful run's high-water mark are read. `force=True` reprocesses everything.
3. **Normalise** names, case and types; **validate** each row; invalid rows go to `rejected_rows`
   with the reason and the original payload (nothing disappears silently).
4. **Deduplicate** on the business key, keeping the latest version.
5. **Impute** only where a rule is declared and defensible (e.g. a missing PO price ← the contract
   price from `supplier_products`); costs with missing amounts stay `NULL` on purpose. Imputed rows
   are flagged.
6. **Quality rules** produce metrics (`quality_results`); a rule with severity `error` fails the run.
7. **Upsert** (idempotent `INSERT … ON CONFLICT DO UPDATE`), chunked so the number of bind
   parameters stays under the database limit (SQLite 32,766, PostgreSQL 65,535 — the latter was a
   real bug found by running the suite on PostgreSQL).
8. **Lineage**: each run records source → table edges, shown as a DAG in the UI.

Dependencies form a DAG (`depends_on`). If an upstream pipeline fails, downstream ones are
**blocked** rather than run on stale or partial data.

## 3. The ontology (`ontology/schema.py`, `ontology/service.py`)

Tables describe storage; an ontology describes **the business**. Each *object type* (Supplier,
Warehouse, Product, Customer, PurchaseOrder, Shipment, Disruption) declares its properties, live
metrics (e.g. a supplier's on-time rate), typed links ("Supplier *supplies* Product",
"Shipment *delivers to* Warehouse") and the **actions** that make sense on it ("simulate failure",
"run redistribution"). The API, graph, entity explorer and assistant tools all read this single
registry, so the same word means the same thing everywhere.

The **knowledge graph** is built from those links with NetworkX. Useful questions become graph
algorithms: *what depends on this supplier?* (descendants), *how are these two entities related?*
(shortest path), *which nodes are critical?* (betweenness centrality: entities that sit on many
supplier → warehouse → customer paths). *What is at risk if this supplier stops?* is answered
deterministically from PO volume shares and days of stock cover (`supplier_impact`), and
stochastically by the simulator.

## 4. Machine learning (`ml/`)

### The rule that matters most: no leakage
A model is only useful if, at prediction time, it uses information that would actually be known.

* **Temporal splits** everywhere (train → validation/calibration → test, by date), never random.
* **Point-in-time features**: a shipment's "supplier late rate" is computed with `merge_asof` over
  shipments that had *already arrived* before it departed.
* The decision threshold and probability calibration are chosen on the calibration window, never on
  the test set.

### Delay classifier (`delay.py`)
Predicts P(arrival > 1 day late). Metrics: ROC-AUC (ranking), **PR-AUC** (more informative with a
30% base rate), **Brier score** (quality of the probabilities themselves). Isotonic regression maps
raw scores to calibrated probabilities. Baselines: prevalence, supplier historical rate, logistic
regression. On this data the logistic regression wins — see README; the honest lesson is that
gradient boosting is not automatically better on small tabular problems with mostly monotone effects.

### Demand forecasting (`forecast.py`)
Weekly units per (warehouse, product). **Direct strategy**: one model per horizon h, each seeing only
data up to the forecast origin. **Poisson objective** because demand is a non-negative count.
Intervals come from quantile models made valid by **conformalised quantile regression**: the
validation window measures how often the raw band misses and widens it accordingly. Metrics:

* MAE (average error in units), RMSE (punishes large errors), **WAPE** = Σ|e| / Σy (scale-free,
  robust to zero weeks), **MASE** = MAE / MAE of the naive forecast in-sample (< 1 means better than
  "same as last week"), bias (systematic over/under-forecasting), and **interval coverage** (should be
  close to the nominal 80%).

### Anomalies (`anomaly.py`) <a id="anomalies"></a>
Isolation Forest isolates points with random splits; outliers need fewer splits. It knows nothing
about time, so it is fed **time-aware features**: cost ratios to a trailing median, and the
*inventory balance residual* `on_hand_t − (on_hand_{t−1} + received − shipped)` — physical stock
must satisfy this identity, so a violation is evidence of a count error. A robust z-score
(median/MAD) baseline is always reported. On inventory the baseline wins (recall 0.93 vs 0.69): an
unsupervised multivariate model is not needed when one well-designed residual already separates the
anomalies. The module docstring records that features were revised after a first evaluation, which
is exactly why quality is re-tested on another seed.

### Supplier risk (`risk.py`)
A **transparent scorecard**, not a black box: seven bounded components (Bayesian-smoothed late rate,
delay severity, trend, concentration, exposure, active disruptions, predicted delay) with documented
weights summing to 1. Smoothing `(late + 3) / (n + 10)` stops a supplier with two shipments and one
late from looking like a 50% risk. Validation compares the ranking with the generator's latent truth
using **Spearman's ρ** (rank correlation).

### Registry (`registry.py`)
Each training run stores parameters, features, metrics, baselines, data window and a data
fingerprint, and becomes the active version. The Model monitoring page is a view on this table.

## 5. Monte Carlo simulation (`simulation/engine.py`)

The question "what if SUP-012 fails for 3 weeks?" has no single answer — demand and delays are
random. The simulator runs N parallel futures (vectorised with NumPy) over a daily horizon with:
negative-binomial demand (forecast uncertainty × Poisson noise), inbound delays drawn with the
**calibrated ML probabilities**, an (s, Q) re-order policy with optional dual sourcing, and closures.

Two statistics that are often confused are reported separately:

* **P5–P95 of outcomes**: how bad *one* month could plausibly be (prediction interval).
* **95% CI of the mean**: how precisely N runs pin down the *expected* impact; it shrinks as √N.

Baseline and scenario use **common random numbers** — the same random draws — so their *difference*
reflects the scenario, not noise. That is why a modest number of runs gives a tight CI on Δcost.

## 6. Optimisation (`optimization/`)

* **Redistribution** is a linear program (GLOP): move surplus between warehouses to minimise
  transfer cost + lost-sale penalty. Only *surplus above safety stock* may leave, so a transfer can
  never create a shortage at its origin. Dual values (shadow prices) of capacity and service
  constraints say what one more unit of capacity or one more point of service is worth.
* **Supplier allocation** is a mixed-integer program (SCIP): binary "lane used" variables are needed
  for minimum order quantities and fixed ordering costs; a diversification cap limits dependence on
  one supplier; a risk penalty prices expected lateness.
* **Baselines** are always computed under the same cost model (do nothing, greedy nearest-surplus,
  incumbent 100%-primary policy), so savings are comparable.
* **Infeasibility** is a result, not an error: when a hard service target cannot be met, the solver
  is re-run with the constraint relaxed to report the best achievable level and which constraint binds.

## 7. The assistant (`assistant/`)

An LLM is good at understanding a question and bad at being the source of numbers. So:

* It may only call **typed tools** (`tools.py`) — each with a Pydantic schema, a permission level
  (`read`, `compute`, `propose`) and a trace entry. There is no free-form SQL, shell or HTTP tool.
* **Grounding**: after the answer is written, every number in it is checked against numbers present
  in that turn's tool outputs (tolerating rounding and % formatting). Unmatched numbers are shown.
* **Untrusted data**: free text from external sources (disruption descriptions) is wrapped and labelled
  as data; text matching injection patterns is flagged at ingestion.
* **Human in the loop**: the `propose` permission can only create a *pending* decision. Approval
  requires the operator token and is written to the audit log with the approver's note.
* Two providers share all of the above: a deterministic rule-based planner (default, free,
  reproducible — clearly labelled as not an LLM) and Claude via the Anthropic SDK when configured.

## 8. Security basics applied (`core/security.py`, `main.py`)

Least privilege (read-only by default, writes need a token, writes disabled if no token configured),
validation at the boundary (ID patterns, list lengths, numeric bounds), rate limiting, CORS
allow-list, security headers, audit log, secrets only from environment variables, `X-Forwarded-For`
trusted only when explicitly configured behind a known proxy. Known gaps are listed in the README.

## 9. Engineering practices

* **Migrations** (Alembic): the schema is versioned; a test asserts that migrations and ORM models
  agree (`alembic check`), and `init-db` stamps databases created before migrations existed.
* **Two databases, one code path**: SQLite for zero-setup development, PostgreSQL in Docker and CI.
  Running the full suite on PostgreSQL found three dialect bugs SQLite had hidden (bind-parameter
  limit, `LIKE` on a JSON column, comparing a boolean with `1`).
* **Tests at three levels**: unit/behavioural (pytest), model-quality evaluation on an unseen seed
  (slow marker), and browser smoke tests of every page (Playwright).
