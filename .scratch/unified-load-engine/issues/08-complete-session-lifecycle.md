# 08 — Complete Session failure, duration, and warmup lifecycle semantics

**What to build:** Extend the unified Session tracer to preserve retry, skip, end, abort, duration,
drain, cancellation, and first-Turn warmup semantics while keeping one Logical Request identity per
Turn and one Attempt identity per physical execution.

**Blocked by:** 07 — Run fixed active Sessions through the unified Trial loop.

Status: resolved

- [x] Retry Turn retains the Logical Request ID, creates a new Attempt ID, preserves bounded retry count, and publishes one Logical Request terminal outcome.
- [x] Skip Turn, end Session, and abort Trial actions produce the established Session and Request facts without duplicate terminal events.
- [x] A completion is resolved before any newly ready Turn or Session is dispatched, including same-tick failures and timers.
- [x] Duration prevents retry and next-Turn Attempt creation once the boundary is observed.
- [x] Active Sessions with unexecuted Turns terminate as `duration_exhausted`, while boundary-before in-flight Attempts drain normally.
- [x] Drain timeout and external cancellation release all Session/task/timer state and preserve one terminal fact per affected Logical Request.
- [x] First-Turn warmup state seeds only the intended Session context and does not share mutable policy state with the measured Trial.
- [x] Dynamic context overflow reports Session/unit identity and MB values without retaining or dispatching the oversized input.
- [x] Public-seam tests cover every error action, retry exhaustion, boundary timing, drain, cancellation, and warmup-seeded context.

## Answer

Implemented through the single Trial-oriented `LoadEngine`, frozen scheduling policy, typed
commands, bounded runtime state, and canonical event/fact lifecycle. The five workload modes have
focused scheduling and engine coverage; no parallel production scheduler remains.
