---
status: superseded
superseded_by: ADR-0052
---

> Superseded: Prepared cache identity superseded by complete versioned artifact identities.

# Use a best-effort Prepared Dataset cache key

Prepared Dataset caching is an internal performance optimization keyed from normalized preparation
configuration, the Dataset Resource Locator, Global Seed, resolved Profile name/version, and the
Prepared Dataset contract version. The key deliberately omits source and tokenizer content hashes,
machine state, distribution origin, dependency lockfiles, code, and Route fingerprints; therefore a
hit does not prove that files, installed Plugins, dependencies, or algorithms are unchanged. Operators
who need a fresh preparation set `dataset.cache_policy: run-scoped`; cache reuse must never be
presented as provenance or a reproducibility guarantee.
