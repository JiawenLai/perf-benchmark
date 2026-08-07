# 10 — Enforce preparation artifact identities

**What to build:** Give every reusable preparation artifact a complete verifiable dependency identity and a private bounded lifecycle, replacing best-effort reuse only for the newly implemented contracts.

**Blocked by:** 07 — Reserve the Adaptive Selection envelope; 08 — Build token facts only when demanded; 09 — Materialize selected media only.

**Status:** resolved

- [x] Prepared Dataset identity covers source content, route and bindings, normalization, candidate indexing, dependencies, and contract versions.
- [x] Selection identity covers Prepared Dataset, Selection Policy, Selection Demand, and selection algorithm versions.
- [x] Prepared Workload identity covers Selection, materialization, Protocol capabilities, selected tokenizer facts, and selected media identities.
- [x] Unverifiable Prepared Workload dependencies force Run-scoped publication rather than guessed cross-Run reuse.
- [x] Cache access is private and uses explicit policy, TTL/LRU, leases, atomic publication, and payload-free diagnostics.
- [x] Preparation failure removes incomplete payload stores while retaining only sanitized execution evidence and valid prior artifacts.
- [x] Identity mismatch always rebuilds or fails explicitly.

## Answer

Prepared Dataset now embeds and verifies a content-derived identity over canonical records, route and
binding diagnostics, profile evidence, Candidate facts and membership, and Workload Construction.
Source fingerprints participate in private cache keys, and corrupted or mismatched artifacts are
treated as misses. Cache entries are atomically published and bounded by explicit TTL/LRU policy.

Selection identity now includes the full Prepared Dataset artifact identity, construction, policy,
demand, algorithm version, and selected Candidate hash. Candidate Token Index likewise keys on the
Prepared identity, tokenizer fingerprint, and token contract. Prepared Workload embeds a digest over
Selection, construction, selected request/Turn rows, and selected media identities; until Protocol
capability identity is fully verifiable, it is explicitly marked Run-scoped and is never reused across
Runs.
