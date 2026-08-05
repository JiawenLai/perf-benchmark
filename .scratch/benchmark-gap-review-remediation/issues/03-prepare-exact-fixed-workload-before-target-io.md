# 03 — Prepare an exact fixed-workload plan before target I/O

**What to build:** Produce a complete prepared snapshot, selection, and Trial allocation before contacting the benchmark target or remote result sink. An impossible fixed workload fails locally with exact supply evidence and produces no target-side traffic.

**Blocked by:** 02 — Prove immutable Hub resource identity.

Status: resolved

- [x] Runtime Hub acquisition explicitly configured for a missing resource may run during preparation, but model discovery, server diagnostics, benchmark protocol requests, and MySQL connectivity checks do not run until exact allocation succeeds.
- [x] Fixed concurrency validates enough initial independent Eligible Units to reach its configured concurrency.
- [x] Fixed active sessions validates enough initial Session units to reach its configured active-session target.
- [x] Exact required supply includes warmup, fixed sweep points, length pairs, repetitions, and reuse/disjoint allocation semantics.
- [x] A supply failure reports eligible, warmup-reserved, measured-reserved, required, and configured target counts in domain terms.
- [x] A supply failure creates no running Run or Trial fact and sends zero requests to local counting model, diagnostics, and MySQL probe services.
- [x] When `target.model` is empty and exact eligibility depends on an auto tokenizer, validation fails locally and instructs the operator to configure an explicit model or exact tokenizer.
- [x] When exact eligibility does not depend on target model identity, an empty target model may still be discovered only after allocation succeeds.
- [x] The resolved target model, tokenizer identity, prepared snapshot, selection, and allocation remain frozen into the final Run manifest.
- [x] Preparation failures release pipeline/cache lifecycle references without deleting reusable prepared artifacts or unrelated user data.
- [x] Application-level tests cover fixed independent and Session workloads, warmup, repetitions, remote-resource preparation, and a successful Run after the reordered preflight.
- [x] CLI and configuration documentation distinguish preparation Hub traffic from benchmark-target preflight traffic.

## Answer

Implemented and verified through the canonical request lifecycle, frozen bindings, fresh-schema
SQLite, transactional projection, and append-only post-process execution seams. The final acceptance
evidence is summarized in this effort's `map.md`.
