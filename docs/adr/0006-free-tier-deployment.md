# ADR 0006 — Free-tier deployment layout

**Status:** accepted and deployed · 2026-12-05 (revised 2026-12-06)

## Decision
* **Front end:** the Next.js static export on Vercel (Hobby), built from `frontend/` on every push to
  `main` (`frontend/vercel.json`, security headers included).
* **API:** the backend Docker image on Render (free web service, Frankfurt), described by
  `render.yaml`. Render deploys are triggered manually from the dashboard (no auto-deploy).
* **Data:** no managed database. The image's default `demo` build stage runs the full bootstrap
  (synthetic data → migrations → ingestion → training) **at build time** into a SQLite file baked into
  the image, and the container starts with `ONTELYS_BOOTSTRAP_ON_START=false`.
* **Writes:** no operator token is configured, so the public instance is read-only. Analyses
  (simulations, optimisations, assistant questions) still run; their run history lives in the
  container's SQLite file and is lost on restart.
* **Limits:** `ONTELYS_MAX_SIMULATION_RUNS=400` on the public instance; heavy computations are
  serialised by a process-wide lock.

## Why not a managed PostgreSQL (the original proposal)
* Free instances sleep after ~15 minutes idle. With an external database, each wake-up would either
  re-run the bootstrap (~3 minutes of CPU at 1 vCPU) or need the bootstrap state to survive outside
  the container. Baking it into the image makes a cold start ~15 seconds.
* Connecting a database would mean entering its credentials in a dashboard, which the automated build
  of this project must not do; the PostgreSQL path stays fully tested in CI and in Docker Compose.

## Measured
* Build-time bootstrap: ~171 s on one CPU. The first Render build stalled during training because
  of BLAS/OpenMP thread oversubscription on the builder; the image now pins `OMP_NUM_THREADS`,
  `OPENBLAS_NUM_THREADS` and `MKL_NUM_THREADS` to 1 and time-boxes the bootstrap to 30 minutes.
* Single-thread training shifts the metrics slightly versus the multi-thread Docker Compose run
  (e.g. delay ROC-AUC 0.694 vs 0.691, supplier-risk ρ 0.48 vs 0.49; forecast WAPE unchanged at 6.9%).
* Memory (512 MB limit): see `docs/PROGRESS.md` for the latest numbers. The first public
  end-to-end test found an out-of-memory kill during a 400-run simulation with mitigation after all
  pages had been browsed; the simulation's peak allocation was then halved (180 → 89.5 MiB, identical
  results) and `MALLOC_ARENA_MAX=2` set to limit allocator fragmentation.

## Consequences
* Cold start after inactivity: the UI shows a "waking up, retry" message for the first ~15–50 s.
* Changing the data or models requires a rebuild and a manual Render deploy.
* The scheduled ingestion workflow stays disabled (it needs a writable instance and a token).
* No paid services are used.
