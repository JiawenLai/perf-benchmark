# 03 — Contract direct Trial runtime access

**What to build:** Complete Trial runtime ownership by removing direct collection manipulation from LoadEngine and routing normal execution, invariant failure, duration, drain, and cancellation through one cleanup and final-snapshot contract.

**Blocked by:** 02 — Deepen Session Trial runtime ownership.

Status: resolved

- [x] LoadEngine no longer reads or mutates concrete runtime collections and interacts only through typed intent methods and immutable views.
- [x] Clock reads, deterministic tick order, policy calls, event publication, duration boundary, drain, and cancellation remain LoadEngine responsibilities.
- [x] Normal completion, external cancellation, drain timeout, oversize failure, stale generation, and invalid command paths use one runtime cleanup contract.
- [x] Cleanup is idempotent and leaves no retained Attempt task, completion payload, timer, deferred unit, or Session reference.
- [x] Final diagnostics and high-water values are obtained only from the immutable runtime snapshot.
- [x] Existing five-mode happy paths and same-tick collision ordering remain behaviorally identical.
- [x] Runtime tests assert transitions, bounds, cleanup, and snapshot behaviour without inspecting implementation collections.
- [x] Production AST/code-size does not exceed the baseline established before this architecture refactor; focused and complete scheduling tests pass.

## Answer

Implemented in the canonical runtime-state, scheduling, workload-feed, fact-ingestion,
projection, and Trial phase modules. Focused contract and architecture tests cover the ticket;
blocking prepared-data access stays behind the async feed thread boundary.
