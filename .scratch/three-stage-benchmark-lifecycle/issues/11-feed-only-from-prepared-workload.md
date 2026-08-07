# 11 — Feed only from Prepared Workload

**What to build:** Migrate all Trial feeds to read one Prepared Workload plus an allocated rank window, completing the runtime separation from Prepared Dataset and Selection payloads.

**Blocked by:** 07 — Reserve the Adaptive Selection envelope; 08 — Build token facts only when demanded; 09 — Materialize selected media only; 10 — Enforce preparation artifact identities.

**Status:** ready-for-agent

- [ ] Independent, Session, fixed Sweep, and Adaptive Trial feeds open no Prepared Dataset or Selection payload source.
- [ ] Static Feed Plans are frozen preparation output while live cursor and prefetch state belong to Load Execution.
- [ ] Feed preserves allocation rank windows, cycle/exhaustion semantics, count and byte bounds, starvation diagnostics, and deterministic order.
- [ ] Multiple Trials can read one Prepared Workload concurrently without mutating it or each other.
- [ ] Feed performs no normalization, Selection, tokenization, media acquisition, or Protocol capability guessing.
- [ ] Existing memory and queue bounds remain observable and enforced.
