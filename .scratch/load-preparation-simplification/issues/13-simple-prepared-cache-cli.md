# 13 — Simplify Prepared Dataset Cache and Add Explicit Clear

**What to build:** Provide fast, predictable Prepared Dataset reuse with only `reuse` and `run-scoped` policies plus one explicit cache-clear workflow.

**Blocked by:** 02 — Freeze One Profile Binding; 11 — Drive Random Generation from the Global Seed.

**Status:** resolved

- [x] The cache key uses resource locator, normalized preparation configuration, Global Seed, Profile name/version, and preparation contract version.
- [x] Source content, tokenizer content, machine state, distribution origin, and dependency lockfiles are not fingerprinted.
- [x] `reuse` retains complete Prepared Dataset artifacts; `run-scoped` releases its artifact after the Run.
- [x] Selection, Prepared Workload, and Execution Plan are not placed in the reusable cache.
- [x] A cache hit validates artifact completeness; invalid entries are removed and rebuilt without fallback or migration.
- [x] A focused CLI command clears reusable Prepared Dataset cache under the configured work area.
- [x] TTL, LRU, background cleanup, automatic source invalidation, and obsolete cache-size settings are removed.
