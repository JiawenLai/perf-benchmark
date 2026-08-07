# 08 — Build token facts only when demanded

**What to build:** Separate Candidate-wide token facts from selected-only tokenization so exact token work follows Selection Policy requirements instead of dataset size by default.

**Blocked by:** 04 — Select and materialize Independent workloads; 05 — Select and materialize Conversation workloads.

**Status:** ready-for-agent

- [ ] A Policy that filters or orders by exact current-tokenizer facts creates a complete Candidate Token Index before Selection.
- [ ] Candidate Token Index identity includes Prepared Dataset, tokenizer fingerprint, and token-count contract version.
- [ ] An identical verified identity reuses the index; any mismatch rebuilds or fails explicitly.
- [ ] Policies that do not need exact Candidate-wide facts do not build the index.
- [ ] When final workload inputs still require token counts, ordinary policies tokenize selected Candidates only.
- [ ] Independent and conversation token counts preserve their respective Candidate boundaries.
