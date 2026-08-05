# 05 — Resolve Session scheduling and remove PolicyParts

**What to build:** Complete typed scheduling resolution for fixed active Sessions and Session request rate, then remove the wide PolicyParts compatibility path so all five workload modes share one real composition seam.

**Blocked by:** 04 — Resolve Independent scheduling through typed adapters.

Status: resolved

- [x] Fixed active Sessions and Session request rate each use one typed adapter containing only mode-specific mapping.
- [x] Session arrival, ready selection, think-time, context, error policy, limits, and options are resolved through the shared resolution module.
- [x] First-turn warmup and measured Session Trials receive isolated policy state and equivalent normalized identities.
- [x] All five modes preserve binding order, policy hash, manifest inputs, capacity limits, and scheduling contract version.
- [x] The wide PolicyParts object, attribute-shape validation, and permanent compatibility routing are removed from production code.
- [x] Runtime snapshot/command policy interfaces are not redesigned or expanded.
- [x] The composition test surface is reduced to external resolved behaviour and explicit adapter contract cases.
- [x] Five-mode composition, warmup-isolation, manifest, and public Trial tests pass with no legacy resolution caller remaining.

## Answer

Implemented in the canonical runtime-state, scheduling, workload-feed, fact-ingestion,
projection, and Trial phase modules. Focused contract and architecture tests cover the ticket;
blocking prepared-data access stays behind the async feed thread boundary.
