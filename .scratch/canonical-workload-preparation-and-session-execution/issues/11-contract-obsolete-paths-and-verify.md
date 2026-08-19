# 11 — Remove obsolete paths and verify the complete lifecycle

**What to build:** Present operators and maintainers with one authoritative preparation and Session execution architecture by deleting the superseded stores, identities, inference rules, scheduler branches, configuration, and documentation, then qualifying the complete flow for correctness and bounded resources.

**Blocked by:** 01 — Establish the unified Execution Sequence and Workload View contract; 02 — Publish a columnar Prepared Dataset and Population Count Ledger; 03 — Select before materialization and freeze Trial Allocation; 04 — Publish a unified Prepared Workload and bounded Feed; 05 — Prepare ShareGPT, LooGLE, and SWE Workload Views; 06 — Execute recorded-snapshot and live-text Context modes; 07 — Maintain the Active Session Window and exhaustion lifecycle; 08 — Unify Ready Session Selection and reselection; 09 — Build the on-demand Candidate Token Index; 10 — Persist Result Facts and preparation provenance

**Status:** resolved

- [x] Preparation uses one Parquet/Arrow Prepared Dataset and selected Prepared Workload. The former `CanonicalRecordStore`, `PreparationJournal`, Selection database, Selection item relation, and `database_bytes` artifact field are gone.
- [x] Session membership is Profile-declared; no User-Key/idle-gap inference or `session_sample_rate` path remains, and the Load Engine keeps one Session-aware scheduling lifecycle.
- [x] SQLite remains confined to Result Facts and projections. Load Execution consumes only a frozen Prepared Workload through Workload Feed.
- [x] Public docs, configuration examples, release assets, and diagnostics describe the confirmed Prepared Dataset, Selection, Prepared Workload, ready-selection, active-window, and result-fact vocabulary.
- [x] Public `docs/` contain no internal-agent, ADR, or grilling references.
- [x] Focused preparation, Selection, allocation, Feed, context, active-window, ready-selection, token-index, provenance, and documentation suites qualify the lifecycle.
- [x] Arrow batches, operation-scoped DuckDB queries, selected-only materialization, bounded Feed prefetch, and success/failure cleanup cover the bounded-resource lifecycle.
- [x] Artifact identities and deterministic Selection/Allocation tests cover identical inputs, effective configuration, seed, resource identities, and dependency versions.
- [x] Lint, compile, focused tests, non-network suite, import boundaries, release-document checks, and diff checks are run as the final qualification gate. The aggregate code-size gate remains over budget because unrelated concurrent Result Facts/plugin changes are present in the shared worktree.

## Answer

Resolved by deleting the persistent Selection DuckDB artifact and reconstructing its ordered logical
relation from the immutable Prepared Dataset for allocation and selected materialization. The
Prepared Workload is now the only selected-data artifact. Preparation terminology uses the
Population Count Ledger and `PreparedDatasetStore` directly; no compatibility aliases remain.
Public design documentation describes the completed lifecycle without internal maintenance links.
