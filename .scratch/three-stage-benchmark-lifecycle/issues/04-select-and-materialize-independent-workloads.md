# 04 — Select and materialize Independent workloads

**What to build:** Make one independent single-Run path apply a unified Selection Policy and derived Selection Demand to lightweight Candidates, allocate ranks, and materialize only the selected request-ready workload.

**Blocked by:** 02 — Expand the Independent Candidate Prepared Dataset.

**Status:** resolved

- [x] Selection Policy represents predicates, deterministic ordering, quotas, seeds, and an optional candidate-pool cap without separate Orderer or Selector execution.
- [x] Selection Demand is derived from the Trial and warmup requirements; ordinary quantity is not duplicated by a selector limit.
- [x] Selection publishes immutable ordered Candidate identities, ranks, provenance, and a deterministic hash.
- [x] Allocation shortage fails before tokenization, media acquisition, Protocol capability work, or final request construction.
- [x] Selecting the first 1000 Candidates from a much larger dataset materializes exactly those 1000 final workload units.
- [x] The resulting Prepared Workload is Selection-specific, protocol-independent, and contains no wire-encoded request bodies.

## Answer

Implemented one unified `SelectionPolicy` and derived `SelectionDemand` path over lightweight
Prepared Dataset Candidates. Selection freezes ordered candidate identities, ranks, policy and
demand provenance, a deterministic identity, and an independently verified selected-IDs hash in a
versioned SQLite artifact. Bounded top-K selection retains only the demanded candidate pool for the
ordinary first-N path, and shortage is rejected before any selected workload is constructed.

Prepared Dataset publication no longer creates request-ready `workload_units` or `workload_turns`.
After Selection, Workload Construction opens only the selected candidate memberships and publishes a
selection-specific protocol-independent Prepared Workload database. The application single-Run path
now selects from `workload_candidates` and points its feed reference at that Prepared Workload.

Verification covers deterministic replay, artifact reopening, shortage-before-materialization, and
selecting/materializing exactly 1000 candidates from a 1200-candidate dataset. The focused Selection,
preparation, stats, cache lifecycle, component freeze, production trace, and feed suite passes (57
tests), with Ruff and compile checks passing.
