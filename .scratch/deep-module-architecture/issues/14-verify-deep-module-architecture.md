# 14 — Verify the deep-module architecture end to end

**What to build:** Prove that the completed deep-module refactor preserves every supported workload, phase, persisted fact, metric, report, and cleanup contract while reducing architectural surface and keeping runtime and projection memory bounded.

**Blocked by:** 13 — Complete Trial phase execution and failure precedence.

Status: resolved

- [x] All five workload modes pass complete public Trial happy paths and deterministic same-tick collision scenarios.
- [x] Independent and Session matrices cover admission outcomes, retry, duration, drain timeout, cancellation, exhaustion, warmup, and terminal cleanup as applicable.
- [x] Scheduling policy hash, bindings, normalized config, manifest inputs, contract version, seed reproducibility, and Trial isolation remain unchanged.
- [x] Prepared Selection rank/cycle behaviour, feed diagnostics, SQLite read-only access, async isolation, and count/MB memory bounds are verified end to end.
- [x] Exact SQLite schema, facts, summaries, quality, metric points, formula version, reports, exports, Post-process Executions, outbox, and remote-sync projections remain unchanged.
- [x] Increasing-workload tests prove runtime feed, Trial state, writer queue, and workload-window projection stay within their configured or O(1) memory bounds.
- [x] No permanent PolicyParts, raw cursor, synchronous runtime feed, wide result-store facade, duplicated phase orchestration, or private-collection test seam remains.
- [x] “Trial Runtime” remains an implementation term and is not added to the domain glossary.
- [x] Production AST/code-size is no larger than the pre-refactor baseline, and architecture boundary tests describe the new canonical seams.
- [x] `uv lock --check`, Ruff, compileall, the complete non-E2E test suite, and `git diff --check` pass; Docker/network/MySQL/model E2E remains unrun without explicit authorization.
- [x] A final Standards/Spec review reports no blocking findings against the parent deep-module architecture specification.

## Answer

Implemented in the canonical runtime-state, scheduling, workload-feed, fact-ingestion,
projection, and Trial phase modules. Focused contract and architecture tests cover the ticket;
blocking prepared-data access stays behind the async feed thread boundary.
