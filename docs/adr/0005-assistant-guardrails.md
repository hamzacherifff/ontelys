# ADR 0005 — Assistant: typed tools, grounding check, human approval

**Status:** accepted · 2026-12-04

## Decision
* The assistant can only call registered tools with Pydantic-validated arguments and a permission
  level (`read`, `compute`, `propose`). No SQL, shell or network tools exist.
* Every number in the final answer is checked against that turn's tool outputs; unmatched numbers are
  surfaced to the user.
* `propose` creates a pending decision; only an operator (bearer token) can approve or reject, and
  both are audited.
* External free text is wrapped as untrusted data; suspicious strings are flagged at ingestion.
* Default provider is a deterministic, clearly-labelled rule-based planner (free, offline,
  reproducible). Claude (`claude-opus-5-5`, Anthropic SDK) is optional via environment variables;
  the same tools, trace and checks apply.

## Consequences
+ The public demo has no API cost and cannot take an action without a human.
− The deterministic planner understands a fixed set of question shapes only.
