# 19 — Contract legacy paths and qualify the lifecycle

**What to build:** Remove the superseded preparation, Selection, Feed, projection, and orchestration authorities after every production path uses the three deep lifecycle stages.

**Blocked by:** 10 — Enforce preparation artifact identities; 12 — Extract the async WorkloadPreparer; 13 — Extract the async LoadExecutor; 15 — Add copy-on-write result schema migration; 18 — Drive Adaptive Runs from canonical projections.

**Status:** resolved

- [x] Production exposes no separate top-level Orderer or Selector Plugin seam and no duplicate selector quantity authority.
- [x] Retired one-shot Workload Builder contracts, final-workload Prepared Dataset schema, and Feed access to Prepared Dataset or Selection payloads have no callers and are removed.
- [x] Mutable Trial projection fields and Run-only post-process authority are no longer treated as canonical result identity.
- [x] The application coordinator only connects WorkloadPreparer, LoadExecutor, and ResultProcessor for ordinary and Adaptive Runs.
- [x] Migration errors identify retired public configuration or artifact versions without keeping a long-lived translation facade.
- [x] Full acceptance covers invalid unselected records, selected-only heavy work, complete conversations, demand shortfall, token and media paths, shared Prepared Workloads, durable facts, canonical adaptive evidence, formula coexistence, post-process isolation, artifact expiry, identity mismatch, and bounded resources.
- [x] Architecture documents and ADR statuses accurately distinguish implemented behavior from any remaining proposed target.

## Answer

The production component graph no longer publishes `orderer` or `selector` slots. Selection bindings
are reconstructed inside the Selection/Trial preparation boundary, so one Selection Policy and its
derived demand remain the only selection authorities. The coordinator now connects the async
`WorkloadPreparer`, `LoadExecutor`, and `ResultProcessor` contracts; adaptive decisions consume the
canonical Trial projection, and report/export/sync attempts are projection-specific.

Legacy dataset configuration is rejected with actionable retirement errors, while preparation and
result artifacts carry explicit schema and dependency identities. Feed execution consumes the
selection-specific Prepared Workload and allocated rank windows only. Architecture ADRs 0051–0053
and the lifecycle documents are marked accepted and describe implemented behavior.

Verification: `1003 passed, 2 skipped` in the non-E2E suite, with the two skips requiring optional
large-data/MySQL environments; Ruff, compilation, lockfile, and diff checks pass.
