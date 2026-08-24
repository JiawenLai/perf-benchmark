# 09 — Cross-seam integration and architecture verification

**What to build:** Verify the four deepened implementations together through the existing application/CLI Run seam. Demonstrate that durable facts, Trial projections, unified runtime behavior, Selection/materialization identity, reports, and operational contracts remain unchanged.

**Blocked by:** 02 — Typed fact commands and atomic batch writers; 04 — Atomic Trial Projection publication; 06 — Trial Terminalization and runtime migration; 08 — Bounded Prepared Workload Materialization

**Status:** resolved

- [x] One deterministic application/CLI Run exercises preparation, Selection, materialization, Load Execution, fact ingestion, projection, and result consumption.
- [x] Persisted Run Facts, Logical Request/Attempt/Session facts, Trial projections, diagnostics, and report outputs remain semantically equivalent.
- [x] Five workload modes preserve same-tick ordering, retry, cancellation, drain, and terminal semantics.
- [x] Selection and Prepared Workload identities, rank allocations, hashes, and artifact completeness remain stable.
- [x] Bounded memory checks cover fact queues/WAL, projection reads, runtime state, and materialization batches.
- [x] Import-boundary, code-size, Ruff, compileall, `git diff --check`, and complete non-E2E regression gates pass.
- [x] No schema, formula, CLI/configuration, Docker, Helm, remote-delivery, migration, fallback, or compatibility changes are introduced.

## Answer

The deterministic local plugin vertical slice now exercises preparation, frozen Selection,
materialization, unified Load Execution, durable facts, projection, and report loading through the
existing application Run seam. It asserts completed Run/Trial status, persisted Attempt evidence,
frozen Selection and Prepared Workload identities, and report consumption without changing schema,
formula, CLI, or deployment contracts.
