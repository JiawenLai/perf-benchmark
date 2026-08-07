# 01 — Persist stage outcomes and Preparation Executions

**What to build:** Give Workload Preparation one auditable lifecycle so every successful or failed attempt publishes a sanitized status identity before later artifact contracts are changed.

**Blocked by:** None — can start immediately.

**Status:** resolved

- [x] A Preparation Execution identity and running status exist before source payload processing begins.
- [x] Successful preparation publishes exactly one immutable success reference and records its produced artifact identities.
- [x] Failed preparation raises a typed failure carrying the persisted execution identity and sanitized diagnostics reference, without returning a mixed partial-success object.
- [x] Cancellation and cleanup retain the primary failure while recording any cleanup failure separately.
- [x] Diagnostics and status records contain no prompt, response body, credentials, headers, or media bytes.

## Answer

Implemented a payload-free `PreparationExecutionStore` and integrated it around the current
`run_benchmark` preparation boundary. Each attempt is persisted as `running` before source payload
processing, then guarded into exactly one `succeeded`, `failed`, or `cancelled` terminal state.
Success publishes a required immutable `PreparationSuccessRef` containing the Prepared Dataset and
Selection identities. Failures publish typed, sanitized errors whose cause and context do not expose
the original payload-bearing exception.

Cleanup failures are recorded as secondary facts without changing an existing primary outcome.
Cleanup exceptions that become primary are re-raised with their payload-bearing exception chain
removed. The current flow, status transitions, artifact freeze point, and cleanup precedence are
documented in the architecture flow and sequence diagrams.

Verification: the focused preparation and cleanup suite passes (`7 passed`); Ruff and `compileall`
pass. The final full suite reached `943 passed, 80 failed, 2 skipped`; the remaining failures are in
the concurrent Dataset Profile/assembly migration and existing E2E CLI argument ordering, outside
this ticket's changes.
