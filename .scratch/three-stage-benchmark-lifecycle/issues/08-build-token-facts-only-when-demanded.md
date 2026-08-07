# 08 — Build token facts only when demanded

**What to build:** Separate Candidate-wide token facts from selected-only tokenization so exact token work follows Selection Policy requirements instead of dataset size by default.

**Blocked by:** 04 — Select and materialize Independent workloads; 05 — Select and materialize Conversation workloads.

**Status:** resolved

- [x] A Policy that filters or orders by exact current-tokenizer facts creates a complete Candidate Token Index before Selection.
- [x] Candidate Token Index identity includes Prepared Dataset, tokenizer fingerprint, and token-count contract version.
- [x] An identical verified identity reuses the index; any mismatch rebuilds or fails explicitly.
- [x] Policies that do not need exact Candidate-wide facts do not build the index.
- [x] When final workload inputs still require token counts, ordinary policies tokenize selected Candidates only.
- [x] Independent and conversation token counts preserve their respective Candidate boundaries.

## Answer

Added a versioned SQLite Candidate Token Index keyed by Prepared Dataset identity, frozen Workload
Construction, tokenizer fingerprint, and token-count contract version. Token-dependent Selection Policy
requires the complete verified index; matching artifacts are reused, while fingerprint or contract
mismatches rebuild or fail explicitly.

Ordinary Selection performs no Candidate-wide tokenization. When exact request input counts are needed,
selected materialization invokes the tokenizer only for records belonging to selected Candidates. Tests
verify call counts, cache reuse/rebuild, exact token-range Selection, and aggregate Session counts that
retain conversation boundaries.
