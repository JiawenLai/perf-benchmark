# deep-module-architecture map

Status: resolved

The later pluggable assembly contract supersedes warm-state handoff: warmup and measured cohorts are isolated. `WorkloadFeed.exhausted()` is a synchronous in-memory observation; all blocking reads use the async thread boundary.

| Ticket | Status |
|---|---|
| [01 — Deepen Independent Trial runtime ownership](issues/01-deepen-independent-trial-runtime.md) | resolved |
| [02 — Deepen Session Trial runtime ownership](issues/02-deepen-session-trial-runtime.md) | resolved |
| [03 — Contract direct Trial runtime access](issues/03-contract-direct-trial-runtime-access.md) | resolved |
| [04 — Resolve Independent scheduling through typed adapters](issues/04-resolve-independent-scheduling.md) | resolved |
| [05 — Resolve Session scheduling and remove PolicyParts](issues/05-resolve-session-scheduling.md) | resolved |
| [06 — Feed frozen Independent Selections asynchronously](issues/06-feed-independent-selections.md) | resolved |
| [07 — Feed Session Turns and contract raw cursor ownership](issues/07-feed-session-turns.md) | resolved |
| [08 — Separate persisted fact ingestion and lifecycle](issues/08-separate-fact-ingestion.md) | resolved |
| [09 — Project Trials atomically with bounded memory](issues/09-project-trials-atomically.md) | resolved |
| [10 — Separate Post-process Execution lifecycle](issues/10-separate-post-process-executions.md) | resolved |
| [11 — Remove the wide result-store facade](issues/11-remove-wide-result-store.md) | resolved |
| [12 — Execute request warmup and measured phases through one seam](issues/12-unify-request-and-measured-phases.md) | resolved |
| [13 — Complete Trial phase execution and failure precedence](issues/13-complete-trial-phase-execution.md) | resolved |
| [14 — Verify the deep-module architecture end to end](issues/14-verify-deep-module-architecture.md) | resolved |

## Verification

- Exact 2026-08-04 commands and results are recorded in
  [benchmark-gap remediation ticket 09](../benchmark-gap-review-remediation/issues/09-reverify-qualification-and-align-documentation.md).
