# 08 — Qualify request-level response cancellation end to end

**What to build:** one final verification proves the complete cancellation contract across Workload,
LoadEngine, Protocol, Transport Runtime, Request Retry, persistence, projections, documentation, and cleanup.

**Blocked by:** 02 — Validate cancellation and Output Chunk capabilities; 03 — Propagate request-only upstream cancellation; 04 — Execute chunk and time cancellation in LoadEngine; 05 — Retry cancelled Logical Requests consistently; 06 — Persist cancellation facts and project cancellation metrics; 07 — Publish the cancellation configuration contract.

**Status:** complete — commits `c3530aa`, `eb43c56`; focused qualification and regression tests pass.

- [x] `LoadEngine.run_trial(...)` contract coverage proves fixed and distributed chunk/time behavior, both race priorities, warmup, non-streaming time, retries, and final facts.
- [x] Concurrent integration coverage proves request-only upstream cancellation and continued shared-client usability.
- [x] Seeded repeatability coverage proves scheduling-order-independent thresholds and independent chunk/time streams.
- [x] Result projections and exports prove policy cancellation is separate from service errors and complete-response metrics.
- [x] Searches prove no public retry-turn or duplicate legacy distribution contract remains.
- [x] Focused tests, static checks, the full test suite, and diff checks pass.
- [x] A final code review finds no unresolved specification, lifecycle, resource, persistence, or coverage defects.
