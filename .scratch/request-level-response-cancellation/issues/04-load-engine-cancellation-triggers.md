# 04 — Execute chunk and time cancellation in LoadEngine

**What to build:** every Attempt in a configured Workload Activation samples chunk/time thresholds and cancels
at the first satisfied condition while preserving authoritative lifecycle ordering and request isolation.

**Blocked by:** 01 — Unify the bounded Distribution contract; 02 — Validate cancellation and Output Chunk capabilities; 03 — Propagate request-only upstream cancellation.

**Status:** complete — commit `810d51d`; LoadEngine cancellation contract tests pass.

- [x] Warmup and measured Attempts independently sample configured thresholds from keyed Global Seed streams.
- [x] Time starts when the Attempt is handed to the Transport Runtime for streaming and non-streaming requests.
- [x] The Nth valid Output Chunk is recorded before chunk cancellation and no later chunk is awaited.
- [x] Chunk and time race, with the first observed condition becoming the single trigger.
- [x] Response completion wins over a same-timestamp cancellation operation; chunk wins an otherwise indistinguishable chunk/time collision.
- [x] Cancellation publishes one cancelled Attempt result with reason `response-stream-policy` and never rewrites timeout, error, or success.
- [x] Timers, observers, Attempt tasks, and permits are released without affecting concurrent requests.
- [x] LoadEngine contract tests cover fixed chunk, fixed time, combined conditions, first chunk, pre-first-output time, non-stream time, warmup, races, and cleanup.
