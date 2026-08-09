# 17 — Build Candidate Token Facts Only on Demand

**What to build:** Restrict complete-universe tokenization to token-based Selection and keep ordinary preparation selected-only.

**Blocked by:** 15 — Freeze Fixed Trial Allocation Before Materialization.

**Status:** resolved

- [x] Selection without input-token predicates creates no Candidate Token Index.
- [x] Input-token Selection uses Historical Prompt Tokens where present and the resolved tokenizer only for missing values.
- [x] The complete Candidate universe is tokenized only when the Selection Policy requires exact token facts.
- [x] Non-token Selection computes any otherwise required Prepared Input Token Count only for selected candidates.
- [x] Conversation candidates reject unsupported single-value token bounds instead of inventing Turn aggregation semantics.
- [x] Exact tokenization failure is terminal and no similar-tokenizer fallback or content fingerprint is introduced.
- [x] Tests cover source usage, mixed source/tokenizer origin, missing tokenizer, cache/reuse behavior, and selected-only work counts.
