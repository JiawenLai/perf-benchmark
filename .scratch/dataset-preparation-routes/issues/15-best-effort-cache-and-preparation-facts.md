# 15 - Best-effort Cache and Preparation Facts

**What to build:** Complete DatasetPreparer publication and reuse for every Route with a deliberately simple
best-effort cache key and independent preparation facts, without creating a manifest or semantic identity
system.

**Blocked by:** 09 - Intent, Resolved Route, and Source CLI Migration; 14 - Deterministic Parallel Random
Generation.

**Status:** ready-for-agent

- [ ] The cache key contains only normalized startup configuration, Dataset Resource Locator, and global
      seed.
- [ ] Identical key inputs reuse a published Prepared Dataset; changing any key input misses.
- [ ] Profile Detection runs before cache lookup, but detection evidence and Plugin catalog contents do not
      become cache validation or provenance identity.
- [ ] Cache hit, miss, bypass, expiry, and cleanup behavior are explicit and observable as diagnostics.
- [ ] Content changes, Plugin changes, tokenizer changes, dependency changes, and code changes are not
      claimed to be detected automatically.
- [ ] Counts, Normalization Rejections, generation statistics, diagnostics, and provenance remain independent
      facts and are transactionally published with the prepared result.
- [ ] Partial builds and failed cache reuse cannot leave an observable incomplete Prepared Dataset.
