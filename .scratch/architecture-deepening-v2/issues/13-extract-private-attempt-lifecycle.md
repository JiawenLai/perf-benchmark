# 13 - Extract the Private Attempt Lifecycle

**What to build:** Concentrate per-Attempt spec creation, lifecycle transitions, observer/client
execution, exception/cancellation conversion, terminal fact selection, and idempotent cleanup inside
the `LoadEngine` implementation without changing its public runtime seam.

**Blocked by:** None - can start immediately.

Status: resolved

- [x] The private module accepts resolved dependencies and does not read config, query registries, or write SQLite.
- [x] It returns immutable lifecycle facts without exposing tasks, queues, timer handles, or mutable Session state.
- [x] LoadEngine retains clock, policy, tick precedence, cross-Attempt ordering, limits, drain, and final snapshots.
- [x] Existing Independent and Session happy paths remain behaviorally equivalent.
- [x] Private implementation tests are replaced by public-seam contract tests where possible.

## Answer

`engine.attempt_lifecycle` owns per-Attempt spec, observer/client invocation, terminal conversion and
cleanup; LoadEngine retains deterministic Trial scheduling and cross-Attempt ordering.
