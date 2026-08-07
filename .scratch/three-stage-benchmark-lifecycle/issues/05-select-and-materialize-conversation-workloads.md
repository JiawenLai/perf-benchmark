# 05 — Select and materialize Conversation workloads

**What to build:** Carry the unified Selection and selected-only materialization path through Session workloads without allowing partial conversations.

**Blocked by:** 03 — Expand the Conversation Candidate Prepared Dataset; 04 — Select and materialize Independent workloads.

**Status:** ready-for-agent

- [ ] Selection consumes conversation Candidates rather than raw Canonical Workload Record ranks.
- [ ] Filtering, ordering, quota, and candidate-pool caps either retain or remove an entire conversation.
- [ ] Allocation quantities count Sessions while preserving all ordered turns in each selected Candidate.
- [ ] Workload Construction materializes only selected conversations into request-ready Session and Turn inputs.
- [ ] Independent and conversation indexing/materialization adapters cannot be mixed within one frozen preparation contract.
