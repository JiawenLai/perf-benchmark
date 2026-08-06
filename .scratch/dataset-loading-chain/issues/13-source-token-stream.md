# 13 - Source Token Stream and Token Corpus Generation

**What to build:** Project all scalar text values from a Prepared Dataset into source-ordered tokens and generate contiguous fixed-size windows with deterministic cycling.

**Blocked by:** 04 - Migrate public profile Normalizers; 07 - Standard local formats and Selection Scopes; 12 - Composed Tokenizer Requirement and resolution.

**Status:** complete

- [x] Questions, answers, metadata values, and other scalar text contribute without field-specific special cases.
- [x] Field names, JSON syntax, null, binary, and media bytes do not contribute.
- [x] Row boundaries disappear and windows are contiguous in source order.
- [x] Exhaustion cycles deterministically; no usable text fails preparation.
- [x] Source identity, tokenizer identity, seed, and generation version are reproducible facts.
