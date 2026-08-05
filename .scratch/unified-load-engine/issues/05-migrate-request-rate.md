# 05 — Migrate request rate to the unified Trial loop

**What to build:** Run request-rate workloads through the same Trial loop with one global open-loop
Permit stream, absolute arrival times, bounded in-flight work, and auditable Unmet Permit behaviour.

**Blocked by:** 04 — Harden the independent-request lifecycle in the unified loop.

Status: resolved

- [x] Deterministic, Poisson, and bursty request-rate arrivals use one Trial-scoped seeded sequence and absolute due offsets.
- [x] Every open-loop opportunity publishes one Permit fact and can admit at most one Logical Request.
- [x] A Permit that cannot dispatch because of capacity, bounded candidate supply, or exhausted eligible work becomes an Unmet Permit without debt or later burst compensation.
- [x] Request rate respects `max_in_flight`, duration closure, drain, cancellation, and Logical Request admission semantics from the unified loop.
- [x] Dispatch lag is measured against the Permit due time without cumulative sleep drift.
- [x] Same configuration and seed produce the same due-time and command sequence under deterministic completion observations.
- [x] Public-seam tests cover global rate, capacity pressure, all-Permit-unmet cases, duration, and same-tick completion/arrival collisions.
- [x] The legacy request-rate execution path is no longer used by migrated tests or canonical composition adapters.

## Answer

Implemented through the single Trial-oriented `LoadEngine`, frozen scheduling policy, typed
commands, bounded runtime state, and canonical event/fact lifecycle. The five workload modes have
focused scheduling and engine coverage; no parallel production scheduler remains.
