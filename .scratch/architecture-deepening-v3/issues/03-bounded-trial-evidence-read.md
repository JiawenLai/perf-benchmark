# 03 — Bounded Trial evidence read

**What to build:** Give Trial Projection a private bounded typed read seam over Persisted Run Facts, measured bounds, frozen Trial projection policy, and the current formula contract. Keep raw SQLite access inside the results implementation and never materialize a complete Trial in Python.

**Blocked by:** None — can start immediately.

**Status:** ready-for-agent

- [ ] `TrialProjection.project(...)` remains the only public projection entry point.
- [ ] Projection reads policy from the Trial's persisted frozen policy, not a caller override.
- [ ] Typed reads are streamed or batched with memory independent of total Trial fact count.
- [ ] Prepared Dataset and Prepared Workload artifacts are never reopened during projection.
- [ ] Raw facts remain unchanged and authoritative.
- [ ] No SQLite cursor, connection, full-Trial snapshot, DataFrame, or list-based read leaks through the seam.
- [ ] Read tests cover window boundaries, missing facts, formula inputs, and bounded high-water behavior.
