# 18 — Drive Adaptive Runs from canonical projections

**What to build:** Coordinate Adaptive Runs by alternating complete Load Execution and canonical Trial Result Processing while keeping online observations non-authoritative.

**Blocked by:** 07 — Reserve the Adaptive Selection envelope; 13 — Extract the async LoadExecutor; 17 — Extract the async ResultProcessor.

**Status:** ready-for-agent

- [ ] Each Adaptive Trial completes Load Execution and durably publishes its terminal facts before projection begins.
- [ ] The next Trial decision consumes the identified canonical Trial Result Projection.
- [ ] Progress counters, reducer snapshots, and other Online Observations cannot satisfy the adaptive evidence contract.
- [ ] Projection failure prevents the next Trial from being issued without rewriting the completed Trial facts.
- [ ] Dynamically issued Trials remain within the frozen Selection envelope and allocations prepared before target traffic.
- [ ] Final Run processing produces a Run-level projection without changing earlier Trial projection identities.
