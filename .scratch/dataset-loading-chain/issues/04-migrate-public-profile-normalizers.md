# 04 - Migrate public profile Normalizers

**What to build:** Move GSM8K, Alpaca, HumanEval, LongBench, MBPP, Math, OpenQA, ShareGPT, MT-Bench, Loogle, and related recipe/profile mappings onto the same Normalizer capability and derive their metadata from the frozen composition.

**Blocked by:** 03 - Migrate core request Normalizers.

**Status:** complete

- [x] Every built-in public profile works through Prepared Dataset lifecycle and produces its declared unit kind.
- [x] Tokenizer, shared-prefix, conversation context, and protocol input requirements come from Normalizer metadata.
- [x] Public profile tests assert generated requests and manifests, not adapter implementation details.
- [x] The migration preserves intentionally supported filters and rejects malformed records deterministically.
