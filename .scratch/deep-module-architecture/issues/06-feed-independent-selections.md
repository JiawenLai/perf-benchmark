# 06 — Feed frozen Independent Selections asynchronously

**What to build:** Supply Independent measured and request-warmup Trials from a frozen Selection through an async-only Prepared workload feed that owns rank windows, cycling, count/MB bounds, SQLite thread isolation, diagnostics, and close lifecycle.

**Blocked by:** 05 — Resolve Session scheduling and remove PolicyParts.

Status: resolved

- [x] A frozen feed plan captures the selected rank window, cycle behaviour, and execution bounds without carrying raw workload configuration.
- [x] Independent measured and request-warmup execution consume the same async-only feed contract.
- [x] The production adapter reads prepared SQLite in read-only mode and moves blocking access across an explicit thread boundary.
- [x] An in-memory adapter implements the same observable contract for focused tests.
- [x] Rank order, rank window, cycle, exhaustion, count bounds, MB bounds, and oversize failure remain equivalent to current Selection semantics.
- [x] Feed diagnostics are returned as an immutable snapshot and contain no prompt or response body.
- [x] Feed close is idempotent and executes after success, engine failure, cancellation, and consumer failure.
- [x] Increasing prepared-data tests prove feed memory high-water is bounded by configuration rather than total dataset size.

## Answer

Implemented in the canonical runtime-state, scheduling, workload-feed, fact-ingestion,
projection, and Trial phase modules. Focused contract and architecture tests cover the ticket;
blocking prepared-data access stays behind the async feed thread boundary.
