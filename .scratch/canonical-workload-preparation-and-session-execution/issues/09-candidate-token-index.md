# 09 — Build the on-demand Candidate Token Index

**What to build:** Let operators use exact input-token Selection bounds on large independent-request populations without always tokenizing, repeating expensive work, or introducing a preparation database.

**Blocked by:** 02 — Publish a columnar Prepared Dataset and Population Count Ledger; 03 — Select before materialization and freeze Trial Allocation

**Status:** resolved

- [x] Selection without input-token bounds neither creates Candidate Token Index nor resolves or invokes a tokenizer for this purpose.
- [x] Token-dependent independent-request Selection creates one immutable columnar token-fact relation plus small metadata for the complete candidate universe.
- [x] Historical Prompt Tokens are preferred, existing Prepared Input Token Count is reused next, and only missing values invoke the resolved current tokenizer in bounded batches.
- [x] Every Selection Input Token Count records whether it came from source usage or current tokenizer; a missing or failed required value terminates preparation.
- [x] Selection joins token facts in DuckDB for range filtering and never performs SQLite or Python per-candidate updates or point lookups.
- [x] Index identity includes Prepared Dataset identity, token-count source policy and contract, and any tokenizer identity/version used for missing values.
- [x] The index is private to the corresponding Prepared Dataset cache; `reuse` retains it and `run-scoped` removes it, with no TTL, LRU, background eviction, or fallback.
- [x] Missing or identity-mismatched index state is atomically replaced, and tests cover reuse, mismatch, failure cleanup, deterministic filtering, and bounded memory.

## Answer

Resolved by the demand-driven columnar Candidate Token Index implementation. The index is created
only for token-bounded Selection, prefers historical/source facts before bounded current-tokenizer
work, stores immutable Parquet facts with identity metadata, and is owned by the Prepared Dataset
cache lifecycle. Focused token-index and prepared-workload tests pass (14 passed on 2026-08-19).
