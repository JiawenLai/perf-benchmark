# 05 — Trial Progress Decision seam

**What to build:** Introduce an internal typed Trial Progress Decision seam for validating the next transition from an immutable Trial runtime view. Keep `LoadEngine.run_trial(...)` as the sole public runtime interface and the sole bounded async loop.

**Blocked by:** None — can start immediately.

**Status:** resolved

- [ ] All five workload modes continue through one `LoadEngine.run_trial(...)` loop.
- [ ] Progress decisions validate candidate, Attempt, Session, and policy references against immutable runtime facts.
- [ ] The internal seam returns typed progress outcomes without mutating runtime state directly.
- [ ] The seam owns no clock, task, queue, network client, SQLite connection, or second loop.
- [ ] Existing event ordering, limits, admission, and bounded-memory behavior remain unchanged.
- [ ] Typed progress tests use immutable runtime views and outcomes, never private runtime collections.
- [ ] No mode-specific runner, public scheduler, compatibility facade, or fallback provider is added.

## Answer

The unified runtime now validates every admission, Session selection, and Attempt completion through
the pure immutable `TrialRuntimeView` / `TrialProgressDecision` seam. It owns no async resources or
runtime state, and all five workload modes continue through `LoadEngine.run_trial(...)`.
