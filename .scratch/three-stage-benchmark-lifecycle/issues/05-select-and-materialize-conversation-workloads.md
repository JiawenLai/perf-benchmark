# 05 — Select and materialize Conversation workloads

**What to build:** Carry the unified Selection and selected-only materialization path through Session workloads without allowing partial conversations.

**Blocked by:** 03 — Expand the Conversation Candidate Prepared Dataset; 04 — Select and materialize Independent workloads.

**Status:** resolved

- [x] Selection consumes conversation Candidates rather than raw Canonical Workload Record ranks.
- [x] Filtering, ordering, quota, and candidate-pool caps either retain or remove an entire conversation.
- [x] Allocation quantities count Sessions while preserving all ordered turns in each selected Candidate.
- [x] Workload Construction materializes only selected conversations into request-ready Session and Turn inputs.
- [x] Independent and conversation indexing/materialization adapters cannot be mixed within one frozen preparation contract.

## Answer

The unified Selection path now treats a Session Candidate as its only addressable unit. Demand and
candidate-pool caps count whole Sessions, while selected materialization reopens every persisted member
record for each selected conversation and preserves its frozen Turn order. Construction identity checks
reject independent/session adapter mixing before materialization.

The conversation acceptance test selects one Candidate from two conversations and proves that both
Turns of the selected conversation, and no Turn from the other conversation, reach Prepared Workload.
