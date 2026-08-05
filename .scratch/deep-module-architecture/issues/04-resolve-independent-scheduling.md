# 04 — Resolve Independent scheduling through typed adapters

**What to build:** Resolve fixed concurrency, request rate, and historical replay through typed mode adapters behind one scheduling-resolution seam so that each Independent mode produces the same frozen Trial input, limits, policy identity, and manifest without duplicated mapping knowledge.

**Blocked by:** 03 — Contract direct Trial runtime access.

Status: resolved

- [x] Fixed concurrency, request rate, and historical replay each have one typed adapter containing only their mode-specific config mapping.
- [x] Registry lookup, binding compatibility, binding order, limit construction, normalized identity, policy construction, and manifest inputs are owned by one resolution module.
- [x] `resolve_trial_input(...)` remains the primary external composition seam and returns behaviourally equivalent frozen Trial inputs.
- [x] Invalid bindings and incompatible mode capabilities fail synchronously before Trial execution.
- [x] Policy hash, normalized configs, binding order, contract version, arrival semantics, and capacity limits remain byte-for-byte or value-for-value equivalent as applicable.
- [x] Each warmup and measured Trial still receives isolated stateful policy instances.
- [x] Composition tests assert resolved inputs and manifests rather than intermediate mapping objects.
- [x] All three Independent modes pass focused composition and public Trial contract tests.

## Answer

Implemented in the canonical runtime-state, scheduling, workload-feed, fact-ingestion,
projection, and Trial phase modules. Focused contract and architecture tests cover the ticket;
blocking prepared-data access stays behind the async feed thread boundary.
