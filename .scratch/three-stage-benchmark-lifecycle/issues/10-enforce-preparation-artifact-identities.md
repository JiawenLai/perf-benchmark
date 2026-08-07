# 10 — Enforce preparation artifact identities

**What to build:** Give every reusable preparation artifact a complete verifiable dependency identity and a private bounded lifecycle, replacing best-effort reuse only for the newly implemented contracts.

**Blocked by:** 07 — Reserve the Adaptive Selection envelope; 08 — Build token facts only when demanded; 09 — Materialize selected media only.

**Status:** ready-for-agent

- [ ] Prepared Dataset identity covers source content, route and bindings, normalization, candidate indexing, dependencies, and contract versions.
- [ ] Selection identity covers Prepared Dataset, Selection Policy, Selection Demand, and selection algorithm versions.
- [ ] Prepared Workload identity covers Selection, materialization, Protocol capabilities, selected tokenizer facts, and selected media identities.
- [ ] Unverifiable Prepared Workload dependencies force Run-scoped publication rather than guessed cross-Run reuse.
- [ ] Cache access is private and uses explicit policy, TTL/LRU, leases, atomic publication, and payload-free diagnostics.
- [ ] Preparation failure removes incomplete payload stores while retaining only sanitized execution evidence and valid prior artifacts.
- [ ] Identity mismatch always rebuilds or fails explicitly.
