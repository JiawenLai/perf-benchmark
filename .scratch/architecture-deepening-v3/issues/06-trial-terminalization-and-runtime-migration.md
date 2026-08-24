# 06 — Trial Terminalization and runtime migration

**What to build:** Concentrate Trial Terminalization inside the unified runtime implementation. Preserve same-tick completion precedence, Logical Request/Attempt/Session terminal uniqueness, retry identity, cancellation, drain timeout, cleanup, error precedence, and event publication across all workload modes.

**Blocked by:** 05 — Trial Progress Decision seam

**Status:** resolved

- [x] Completion, timer, Permit, and input precedence remains deterministic at the same tick.
- [x] A retry creates a new Attempt while retaining Logical Request identity.
- [x] External cancellation and drain timeout produce one terminal fact per affected lifecycle object.
- [x] Session and Turn terminal facts remain ordered and unique.
- [x] Primary execution errors retain precedence while cleanup failures remain observable diagnostics.
- [x] Existing five-mode `run_trial(...)` behavior and persisted facts remain equivalent.
- [x] Runtime tests cover terminalization through public execution plus narrow typed transition tests.

## Answer

`TrialTerminalization` concentrates same-tick completion precedence, retry Attempt identity, cleanup,
and Session/Request terminal fact publication while `LoadEngine` retains the single bounded async
loop and task ownership. Existing unified runtime tests cover retry identity, cancellation, drain
timeout, cleanup-error precedence, and unique ordered Session/Request terminals.
