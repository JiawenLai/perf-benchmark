# 14 - Dataset-free and Empirical Generation

**What to build:** Support explicit synthetic generation without a source Dataset and a separate Empirical Generation capability that learns source length and conversation distributions without conflating the two modes.

**Blocked by:** 12 - Composed Tokenizer Requirement and resolution.

**Status:** complete

- [x] A generator declaring no source requirement can prepare without `dataset.path`.
- [x] Explicit synthetic distributions remain distinct from empirical learned distributions.
- [x] Empirical generation learns lengths, session shape, turn growth, and correlations in bounded memory.
- [x] Repeated generation with the same source identity, tokenizer, seed, and version is identical.
- [x] Generation facts are included in provenance and diagnostics.
