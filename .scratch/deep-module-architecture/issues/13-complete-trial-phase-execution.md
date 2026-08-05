# 13 — Complete Trial phase execution and failure precedence

**What to build:** Add first-turn warmup and warm-state handoff to the unified Trial phase executor, enforce deterministic failure precedence, and remove the remaining duplicated warmup and measured orchestration paths.

**Blocked by:** 12 — Execute request warmup and measured phases through one seam.

Status: resolved

- [x] First-turn warmup is represented by a typed phase intent and preserves Session eligibility, warmed context, policy isolation, and measured handoff semantics.
- [x] Every Trial, with any supported warmup combination, enters the unified phase execution seam exactly once from application orchestration.
- [x] Persistence failure is primary when present; otherwise the earliest execution failure is preserved.
- [x] Cleanup failures are retained as diagnostics and do not replace the primary failure.
- [x] All safe cleanup steps run after engine failure, publisher failure, persistence failure, cancellation, and first-turn warmup failure.
- [x] Trial and Run status transitions, policy trace, persisted facts, summary, quality, sweep behaviour, and remote sync remain equivalent.
- [x] Legacy request-warmup, first-turn-warmup, measured orchestration, persistence callbacks, and private-helper monkeypatch tests are removed or contracted.
- [x] Integration tests use temporary SQLite and an in-memory protocol adapter to verify success and the complete failure-precedence matrix.

## Answer

Implemented in the canonical runtime-state, scheduling, workload-feed, fact-ingestion,
projection, and Trial phase modules. Focused contract and architecture tests cover the ticket;
blocking prepared-data access stays behind the async feed thread boundary.

The later pluggable-run-assembly decision supersedes warm-state handoff: first-turn warmup uses an
isolated cohort and does not transfer response-derived context into the measured cohort. Failure
precedence remains persistence first, then the earliest execution failure, with cleanup failures
retained as diagnostics.
