# 03 — Bounded Trial evidence read

**What to build:** Give Trial Projection a private bounded typed read seam over Persisted Run Facts, measured bounds, frozen Trial projection policy, and the current formula contract. Keep raw SQLite access inside the results implementation and never materialize a complete Trial in Python.

**Blocked by:** None — can start immediately.

**Status:** resolved

- [x] `TrialProjection.project(...)` remains the only public projection entry point.
- [x] Projection reads policy from the Trial's persisted frozen policy, not a caller override.
- [x] Typed reads are streamed or batched with memory independent of total Trial fact count.
- [x] Prepared Dataset and Prepared Workload artifacts are never reopened during projection.
- [x] Raw facts remain unchanged and authoritative.
- [x] No SQLite cursor, connection, full-Trial snapshot, DataFrame, or list-based read leaks through the seam.
- [x] Read tests cover window boundaries, missing facts, formula inputs, and bounded high-water behavior.

## Answer

Trial Projection now uses a private bounded evidence reader for high-cardinality metric,
workload, session-turn, and cache facts. Reads use `fetchmany()` and expose typed iterators to
the existing formula and window helpers; scalar aggregates remain SQLite-owned. Projection still
loads the persisted Trial policy and publishes through the existing public seam without reopening
Prepared Dataset or Prepared Workload artifacts. Public projection regressions and a configured
batch high-water test pass.
