# 06 — Enforce the SQLite Facts and Result Projection boundary

**What to build:** Keep SQLite as the single Authoritative Fact Store and Projection Store, and route
all formal output through versioned Result Projection. Console, HTML, CSV/XLSX, analyzers, and remote
Result Sinks must consume read-only projections rather than recomputing metrics from raw facts or
Online Observation.

**Blocked by:** 03 — Make LoadEngine the sole Runtime scheduling authority

**Status:** resolved

- [x] Load Execution persists complete bounded Run, Trial, Session, Turn, Logical Request, Attempt, event, diagnostic, and terminal facts to the authoritative store.
- [x] Result Processing creates an identified, versioned, idempotent Result Projection from persisted facts only.
- [x] Console, HTML, CSV/XLSX, analyzer, exporter, and Result Sink paths consume the same projection contract and formula version.
- [x] Online Observation and telemetry cannot publish formal metric values or overwrite authoritative facts.
- [x] Projection and post-run tests prove deterministic repeated reads, read-only consumers, delivery isolation, and preservation of partial or incomplete facts as diagnostics without publishing invalid conclusions.

## Answer

SQLite remains the single Authoritative Fact Store and Projection Store. `run_projection`, `report_facts`, and `baseline` read versioned projections, and Console/HTML/CSV/XLSX/analyzers/Result Sinks consume only those projections. `test_dedicated_fact_reports`, `test_baseline_analyzer`, and the projection/post-run suites cover read-only consumers and partial-fact diagnostics.
