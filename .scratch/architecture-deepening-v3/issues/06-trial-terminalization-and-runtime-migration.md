# 06 — Trial Terminalization and runtime migration

**What to build:** Concentrate Trial Terminalization inside the unified runtime implementation. Preserve same-tick completion precedence, Logical Request/Attempt/Session terminal uniqueness, retry identity, cancellation, drain timeout, cleanup, error precedence, and event publication across all workload modes.

**Blocked by:** 05 — Trial Progress Decision seam

**Status:** ready-for-agent

- [ ] Completion, timer, Permit, and input precedence remains deterministic at the same tick.
- [ ] A retry creates a new Attempt while retaining Logical Request identity.
- [ ] External cancellation and drain timeout produce one terminal fact per affected lifecycle object.
- [ ] Session and Turn terminal facts remain ordered and unique.
- [ ] Primary execution errors retain precedence while cleanup failures remain observable diagnostics.
- [ ] Existing five-mode `run_trial(...)` behavior and persisted facts remain equivalent.
- [ ] Runtime tests cover terminalization through public execution plus narrow typed transition tests.
