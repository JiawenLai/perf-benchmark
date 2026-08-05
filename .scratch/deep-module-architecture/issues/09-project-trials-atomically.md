# 09 — Project Trials atomically with bounded memory

**What to build:** Recompute and persist each Trial summary, quality result, metric points, diagnostics, and completed status through one focused transaction while replacing workload-window row materialization with an exact single-pass O(1)-memory accumulator.

**Blocked by:** 08 — Separate persisted fact ingestion and lifecycle.

Status: resolved

- [x] Trial projection reads persisted Logical Request, Attempt, Permit, Session, token, latency, and diagnostic facts as its authoritative input.
- [x] Summary, goodput, sweep guard, capacity quality, metric points, and diagnostics retain their current formulas and exact observable values.
- [x] Metric points and quality outputs are persisted before the Trial is marked completed within one transaction.
- [x] Any projection failure rolls back partial metric points, diagnostics, quality changes, and completed status.
- [x] Workload-window calculations consume completion-ordered rows once and use O(1) Python auxiliary memory.
- [x] Boundary timestamps, sparse windows, cached tokens, empty results, failed/rejected/expired requests, and Session facts retain current handling.
- [x] Temporary-SQLite equivalence tests verify exact summaries, metric points, formula version, quality, diagnostics, and status.
- [x] Increasing-fact tests demonstrate projection memory does not grow linearly with successful request count.

## Answer

Implemented in the canonical runtime-state, scheduling, workload-feed, fact-ingestion,
projection, and Trial phase modules. Focused contract and architecture tests cover the ticket;
blocking prepared-data access stays behind the async feed thread boundary.
