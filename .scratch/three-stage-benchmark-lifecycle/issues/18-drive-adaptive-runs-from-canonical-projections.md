# 18 — Drive Adaptive Runs from canonical projections

**What to build:** Coordinate Adaptive Runs by alternating complete Load Execution and canonical Trial Result Processing while keeping online observations non-authoritative.

**Blocked by:** 07 — Reserve the Adaptive Selection envelope; 13 — Extract the async LoadExecutor; 17 — Extract the async ResultProcessor.

**Status:** resolved

- [x] Each Adaptive Trial completes Load Execution and durably publishes its terminal facts before projection begins.
- [x] The next Trial decision consumes the identified canonical Trial Result Projection.
- [x] Progress counters, reducer snapshots, and other Online Observations cannot satisfy the adaptive evidence contract.
- [x] Projection failure prevents the next Trial from being issued without rewriting the completed Trial facts.
- [x] Dynamically issued Trials remain within the frozen Selection envelope and allocations prepared before target traffic.
- [x] Final Run processing produces a Run-level projection without changing earlier Trial projection identities.

## Answer

The adaptive loop now projects each completed Trial's durable facts before recording evidence or issuing
the next Trial. Adaptive metric values are read from the identified Trial Result Projection; projection
failure exits before cursor advancement. Online objects are rejected by formal projection. Final Run
processing publishes a separate Run-level projection while immutable Trial projection identities remain
unchanged and all rank claims stay inside the prepared adaptive envelope.
