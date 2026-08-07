# 19 — Contract legacy paths and qualify the lifecycle

**What to build:** Remove the superseded preparation, Selection, Feed, projection, and orchestration authorities after every production path uses the three deep lifecycle stages.

**Blocked by:** 10 — Enforce preparation artifact identities; 12 — Extract the async WorkloadPreparer; 13 — Extract the async LoadExecutor; 15 — Add copy-on-write result schema migration; 18 — Drive Adaptive Runs from canonical projections.

**Status:** ready-for-agent

- [ ] Production exposes no separate top-level Orderer or Selector Plugin seam and no duplicate selector quantity authority.
- [ ] Retired one-shot Workload Builder contracts, final-workload Prepared Dataset schema, and Feed access to Prepared Dataset or Selection payloads have no callers and are removed.
- [ ] Mutable Trial projection fields and Run-only post-process authority are no longer treated as canonical result identity.
- [ ] The application coordinator only connects WorkloadPreparer, LoadExecutor, and ResultProcessor for ordinary and Adaptive Runs.
- [ ] Migration errors identify retired public configuration or artifact versions without keeping a long-lived translation facade.
- [ ] Full acceptance covers invalid unselected records, selected-only heavy work, complete conversations, demand shortfall, token and media paths, shared Prepared Workloads, durable facts, canonical adaptive evidence, formula coexistence, post-process isolation, artifact expiry, identity mismatch, and bounded resources.
- [ ] Architecture documents and ADR statuses accurately distinguish implemented behavior from any remaining proposed target.
