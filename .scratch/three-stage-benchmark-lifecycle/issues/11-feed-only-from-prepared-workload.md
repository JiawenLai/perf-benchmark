# 11 — Feed only from Prepared Workload

**What to build:** Migrate all Trial feeds to read one Prepared Workload plus an allocated rank window, completing the runtime separation from Prepared Dataset and Selection payloads.

**Blocked by:** 07 — Reserve the Adaptive Selection envelope; 08 — Build token facts only when demanded; 09 — Materialize selected media only; 10 — Enforce preparation artifact identities.

**Status:** resolved

- [x] Independent, Session, fixed Sweep, and Adaptive Trial feeds open no Prepared Dataset or Selection payload source.
- [x] Static Feed Plans are frozen preparation output while live cursor and prefetch state belong to Load Execution.
- [x] Feed preserves allocation rank windows, cycle/exhaustion semantics, count and byte bounds, starvation diagnostics, and deterministic order.
- [x] Multiple Trials can read one Prepared Workload concurrently without mutating it or each other.
- [x] Feed performs no normalization, Selection, tokenization, media acquisition, or Protocol capability guessing.
- [x] Existing memory and queue bounds remain observable and enforced.

## Answer

Selection ranks are now copied into the immutable selection-specific Prepared Workload artifact.
`SqliteWorkloadFeed` opens only that database read-only; it no longer opens the Selection database,
attaches Prepared Dataset, or has any route to canonical records or Candidate payloads. Legacy prepared
inputs are copied into the same selected Prepared Workload shape before runtime.

Feed cursor, prefetch, rank windows, cycle/exhaustion, count/byte limits, starvation diagnostics, and
concurrent reader isolation remain unchanged. The feed/fixed/adaptive/session/media suite passes (40
tests), including an acceptance test that deletes the Selection database before Feed starts.
