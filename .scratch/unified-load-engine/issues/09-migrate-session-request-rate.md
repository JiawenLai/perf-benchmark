# 09 — Migrate Session request rate to the unified Trial loop

**What to build:** Run Session request-rate workloads through the unified loop so one global Permit
stream chooses between ready Turns and admissible new Sessions under explicit policy, without a
Session-owned scheduler loop.

**Blocked by:** 05 — Migrate request rate to the unified Trial loop; 08 — Complete Session failure, duration, and warmup lifecycle semantics.

Status: resolved

- [x] One Trial-scoped Permit stream controls all Turn dispatches, regardless of how many Sessions are active.
- [x] A Permit can select an existing ready Turn or the first Turn of an admissible new Session according to the resolved admission policy.
- [x] Weighted ready-vs-new selection is reproducible from seed and never exceeds active Session or in-flight Attempt limits.
- [x] Fixed Session arrival rate and historical Session arrival remain Session-admission facts rather than Permit facts.
- [x] Permits expiring while all Sessions are thinking or capacity-bound become Unmet Permits with explicit reasons and no debt.
- [x] Skip-first-Turn, maximum requested Turns, warmup-resume state, context, retry, and Session terminal semantics match the unified Session lifecycle.
- [x] Same-tick completion, think-time timer, new Session availability, and Permit due time follow the common completion-first ordering.
- [x] Public-seam tests cover global rate, all admission variants, thinking gaps, capacity pressure, seed reproducibility, duration, and historical Session starts.
- [x] No migrated Session request-rate path calls a controller `drive` method or Session-specific async runner.

## Answer

Implemented through the single Trial-oriented `LoadEngine`, frozen scheduling policy, typed
commands, bounded runtime state, and canonical event/fact lifecycle. The five workload modes have
focused scheduling and engine coverage; no parallel production scheduler remains.
