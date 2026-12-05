# ADR 0004 — Evaluation rules for models and optimisers

**Status:** accepted · 2026-12-04

## Decision
* Temporal splits only; features computed point-in-time; thresholds/calibration on a dedicated window.
* Every model is registered with at least one simple baseline evaluated on the same test window.
* Results are reported even when the baseline wins (delay: logistic regression; inventory anomalies:
  robust z-score).
* Synthetic ground truth is used only for evaluation, never for fitting.
* Quality assertions run on a seed different from the development seed (slow test marker).
* Optimisers are compared with baselines under the same cost model; infeasibility is reported with a
  diagnosis.

## Consequences
+ Numbers in the README can be trusted as far as synthetic data allows.
− Some headline numbers are unflattering by design.
