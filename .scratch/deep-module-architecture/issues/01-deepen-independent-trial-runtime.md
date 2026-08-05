# 01 — Deepen Independent Trial runtime ownership

**What to build:** Make Independent workloads run through a deep private Trial runtime state variant that owns lifecycle transitions, Attempt references, count/MB bounds, high-water accounting, cleanup, and the immutable final snapshot while preserving the existing public Trial execution contract.

**Blocked by:** None — can start immediately.

Status: resolved

- [x] Fixed concurrency completes one full public-seam Trial through the new Independent runtime variant with unchanged Logical Request, Attempt, event, and summary semantics.
- [x] Request-rate and historical-replay workloads can use the same runtime variant without introducing mode-specific runtime collections.
- [x] Admit, Defer, Reject, retry, completion, expiry, cancellation, and drain transitions are applied through typed runtime operations rather than arbitrary collection mutation.
- [x] Buffered/deferred units, in-flight Attempts, timers, references, and high-water values remain within the existing count/MB limits.
- [x] Terminal facts release the corresponding Independent runtime references within the same lifecycle cycle.
- [x] The immutable final snapshot exposes diagnostics and counters without exposing concrete dict, set, heap, queue, task, or cursor state.
- [x] `LoadEngine.run_trial(...)`, deterministic tick order, policy snapshot/command semantics, policy identity, and scheduling contract version remain unchanged.
- [x] Focused runtime and public-seam tests, Ruff, compileall, and `git diff --check` pass.

## Answer

Implemented in the canonical runtime-state, scheduling, workload-feed, fact-ingestion,
projection, and Trial phase modules. Focused contract and architecture tests cover the ticket;
blocking prepared-data access stays behind the async feed thread boundary.
