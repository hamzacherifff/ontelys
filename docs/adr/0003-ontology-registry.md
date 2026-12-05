# ADR 0003 — Ontology as a code registry over canonical tables

**Status:** accepted · 2026-12-04

## Context
Pages, graph, search and assistant tools all need the same notion of "Supplier", its links and metrics.

## Decision
A single Python registry (`ontology/schema.py`) declares object types, properties, metrics (SQL),
links and actions. It maps onto canonical relational tables; the graph is derived from it with
NetworkX on demand (cached), not stored in a graph database.

## Consequences
+ One source of truth; adding a type updates explorer, graph, search and tools together.
+ No extra infrastructure. Graph sizes in the demo (~10^4 nodes) are comfortably in-memory.
− Not suited to very large graphs or user-defined types at runtime; a graph store or a
  metadata-driven registry would be needed for that.
