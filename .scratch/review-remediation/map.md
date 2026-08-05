# review-remediation map

Status: resolved

The later canonical storage policy supersedes remote-only deletion. Local SQLite is always retained; MySQL remains a durable projection and retry target.

| Ticket | Status |
|---|---|
| [01 — Canonical fresh result schema](issues/01-canonical-fresh-result-schema.md) | resolved |
| [02 — Typed admission terminal facts](issues/02-typed-admission-terminal-facts.md) | resolved |
| [03 — Terminal export executions](issues/03-terminal-export-executions.md) | resolved |
| [04 — Durable remote-sync executions](issues/04-durable-remote-sync-executions.md) | resolved |
| [05 — Authoritative resolved dataset plan](issues/05-authoritative-resolved-dataset-plan.md) | resolved |
| [06 — Command-driven request admission](issues/06-command-driven-request-admission.md) | resolved |
| [07 — End-to-end verification and alignment](issues/07-end-to-end-verification-and-alignment.md) | resolved |
| [08 — Deep-freeze frozen plugin bindings](issues/08-deep-freeze-plugin-bindings.md) | resolved |
| [09 — Freeze complete dataset construction inputs](issues/09-complete-resolved-dataset-plan.md) | resolved |
| [10 — Preserve one Logical Request across retries](issues/10-logical-request-retry-lifecycle.md) | resolved |
| [11 — Enforce one-way Post-process termination](issues/11-one-way-post-process-termination.md) | resolved |
| [12 — Require frozen result-sink identity for sync](issues/12-frozen-result-sink-sync-identity.md) | resolved |
| [13 — Verify the exact canonical result schema](issues/13-exact-canonical-schema-verification.md) | resolved |
| [14 — Persist distinct demand and execution metrics](issues/14-distinct-demand-execution-metrics.md) | resolved |
| [15 — Reverify remediation and align architecture records](issues/15-remediation-reverification.md) | resolved |

## Verification

- Exact 2026-08-04 commands and results are recorded in
  [benchmark-gap remediation ticket 09](../benchmark-gap-review-remediation/issues/09-reverify-qualification-and-align-documentation.md).
