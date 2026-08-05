# 03 — Run a fixed-concurrency tracer through the unified Trial loop

**What to build:** Make fixed concurrency complete a successful end-to-end Trial through
`LoadEngine.run_trial(...)`, proving the new Trial seam and unique async loop with real Logical
Request, Attempt, event, summary, and bounded-cursor behaviour while legacy modes remain available.

**Blocked by:** 02 — Resolve frozen Trial scheduling inputs.

Status: resolved

- [x] An always-admitted fixed-concurrency Trial runs only through the new Trial-level interface and unified loop.
- [x] The loop reads the monotonic clock once per tick and processes ready Attempt completions by dispatch sequence.
- [x] Logical Request and Attempt identities, scheduled/started/completed facts, summary counts, and maximum in-flight count are correct.
- [x] Concurrency never exceeds the configured limit and cursor fetching respects unit and MB limits.
- [x] Completion data and finished tasks are released after their facts are published rather than retained for Trial history.
- [x] Snapshot and command objects contain references and domain intent, not prompt, response, cursor, task, or mutable runtime objects.
- [x] Existing production modes that have not migrated remain green through explicitly temporary expansion adapters.
- [x] Public-seam tests use deterministic dependencies and do not inspect internal queue or task structures.

## Answer

Implemented through the single Trial-oriented `LoadEngine`, frozen scheduling policy, typed
commands, bounded runtime state, and canonical event/fact lifecycle. The five workload modes have
focused scheduling and engine coverage; no parallel production scheduler remains.
