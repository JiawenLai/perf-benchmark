# 09 — Materialize selected media only

**What to build:** Keep unresolved Media Locators in the complete Prepared Dataset and acquire, validate, and publish media only for selected workload inputs.

**Blocked by:** 05 — Select and materialize Conversation workloads.

**Status:** resolved

- [x] Full-scope canonical validation preserves Media Locators without downloading unselected media.
- [x] Selected materialization enforces media acquisition, content identity, per-item and aggregate bounds, and Protocol capabilities.
- [x] Prepared Workload contains Media References rather than embedded bytes or unresolved source locations.
- [x] Prepared Media Store is owned, leased, atomically published, and evicted with its Prepared Workload.
- [x] Selecting 1000 Candidates localizes only media referenced by those selected Candidates.
- [x] Load Execution never downloads or guesses media compatibility.

## Answer

Canonical records retain unresolved `MediaLocator` values through full-scope validation. During
selected Workload Construction those locators become `MediaReference` values, and a
Selection-specific `PreparedMediaStore` acquires and validates only media reachable from selected
Candidates. It enforces kind, content identity, per-request, per-item, aggregate byte, and item-count
bounds, then atomically publishes content-addressed files beside the Prepared Workload.

The runtime feed receives only prepared local Media References; it no longer performs remote source
acquisition. Multimodal tests pass (6 tests), including a missing-media Candidate excluded by Selection
that produces no error or media I/O.
