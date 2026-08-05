# unified-load-engine map

Status: resolved

Resolved through the canonical implementation and its focused contract tests.

| Ticket | Status |
|---|---|
| [01 — Establish the canonical MB memory contract](issues/01-canonical-mb-memory-contract.md) | resolved |
| [02 — Resolve frozen Trial scheduling inputs](issues/02-resolve-frozen-trial-scheduling-inputs.md) | resolved |
| [03 — Run a fixed-concurrency tracer through the unified Trial loop](issues/03-fixed-concurrency-tracer.md) | resolved |
| [04 — Harden the independent-request lifecycle in the unified loop](issues/04-harden-independent-request-lifecycle.md) | resolved |
| [05 — Migrate request rate to the unified Trial loop](issues/05-migrate-request-rate.md) | resolved |
| [06 — Migrate historical replay to the unified Trial loop](issues/06-migrate-historical-replay.md) | resolved |
| [07 — Run fixed active Sessions through the unified Trial loop](issues/07-fixed-active-sessions-tracer.md) | resolved |
| [08 — Complete Session failure, duration, and warmup lifecycle semantics](issues/08-complete-session-lifecycle.md) | resolved |
| [09 — Migrate Session request rate to the unified Trial loop](issues/09-migrate-session-request-rate.md) | resolved |
| [10 — Switch application, warmup, and policy identity to the Trial seam](issues/10-switch-application-and-policy-identity.md) | resolved |
| [11 — Remove legacy scheduler and byte interfaces](issues/11-contract-legacy-scheduler-and-bytes.md) | resolved |
| [12 — Verify the unified scheduling contract end to end](issues/12-verify-unified-scheduling-contract.md) | resolved |

## Verification

- Exact 2026-08-04 commands and results are recorded in
  [benchmark-gap remediation ticket 09](../benchmark-gap-review-remediation/issues/09-reverify-qualification-and-align-documentation.md).
