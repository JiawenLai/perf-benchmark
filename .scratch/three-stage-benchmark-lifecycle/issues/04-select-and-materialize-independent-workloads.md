# 04 — Select and materialize Independent workloads

**What to build:** Make one independent single-Run path apply a unified Selection Policy and derived Selection Demand to lightweight Candidates, allocate ranks, and materialize only the selected request-ready workload.

**Blocked by:** 02 — Expand the Independent Candidate Prepared Dataset.

**Status:** ready-for-agent

- [ ] Selection Policy represents predicates, deterministic ordering, quotas, seeds, and an optional candidate-pool cap without separate Orderer or Selector execution.
- [ ] Selection Demand is derived from the Trial and warmup requirements; ordinary quantity is not duplicated by a selector limit.
- [ ] Selection publishes immutable ordered Candidate identities, ranks, provenance, and a deterministic hash.
- [ ] Allocation shortage fails before tokenization, media acquisition, Protocol capability work, or final request construction.
- [ ] Selecting the first 1000 Candidates from a much larger dataset materializes exactly those 1000 final workload units.
- [ ] The resulting Prepared Workload is Selection-specific, protocol-independent, and contains no wire-encoded request bodies.
