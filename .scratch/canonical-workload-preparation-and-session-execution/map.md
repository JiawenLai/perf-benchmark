# Canonical Workload Preparation And Session Execution

Status: in-progress

Parent specification: [spec.md](spec.md)

| Ticket | Status | Blocked by |
|---|---|---|
| [01 — Establish the unified Execution Sequence and Workload View contract](issues/01-unified-execution-sequence-and-workload-views.md) | resolved | None |
| [02 — Publish a columnar Prepared Dataset and Population Count Ledger](issues/02-columnar-prepared-dataset-and-population-counts.md) | ready-for-agent | 01 |
| [03 — Select before materialization and freeze Trial Allocation](issues/03-selection-and-trial-allocation.md) | ready-for-agent | 01, 02 |
| [04 — Publish a unified Prepared Workload and bounded Feed](issues/04-prepared-workload-and-bounded-feed.md) | ready-for-agent | 03 |
| [05 — Prepare ShareGPT, LooGLE, and SWE Workload Views](issues/05-conversation-dataset-workload-views.md) | ready-for-agent | 02, 03, 04 |
| [06 — Execute recorded-snapshot and live-text Context modes](issues/06-context-modes.md) | ready-for-agent | 04, 05 |
| [07 — Maintain the Active Session Window and exhaustion lifecycle](issues/07-active-session-window-and-exhaustion.md) | ready-for-agent | 04, 05 |
| [08 — Unify Ready Session Selection and reselection](issues/08-ready-selection-and-reselection.md) | ready-for-agent | 06, 07 |
| [09 — Build the on-demand Candidate Token Index](issues/09-candidate-token-index.md) | ready-for-agent | 02, 03 |
| [10 — Persist Result Facts and preparation provenance](issues/10-result-facts-and-provenance.md) | ready-for-agent | 03, 04, 07, 08, 09 |
| [11 — Remove obsolete paths and verify the complete lifecycle](issues/11-contract-obsolete-paths-and-verify.md) | ready-for-agent | 01-10 |

The initial frontier is ticket 01. Ticket 09 may proceed in parallel with tickets 04-08 after tickets 02 and
03 resolve. Ticket 11 is the final contraction and qualification gate.
