# 06 — Derive Fixed Sweep and warmup demand

**What to build:** Make fixed Sweeps derive one authoritative Selection Demand and frozen warmup/measured allocations before materializing one Prepared Workload shared by their Trials.

**Blocked by:** 04 — Select and materialize Independent workloads; 05 — Select and materialize Conversation workloads.

**Status:** ready-for-agent

- [ ] Trial descriptions, warmup, measured count, concurrency multiplier, and reuse/disjoint rules produce one demand authority.
- [ ] Warmup Units and Measured Units satisfy the frozen Run-wide isolation and reuse rules.
- [ ] A final shortfall fails before heavy materialization or target benchmark traffic.
- [ ] Multiple Trials sharing one Selection reuse one Prepared Workload through distinct immutable rank windows.
- [ ] Selection and allocation identities record the effective demand and Candidate hashes needed for audit.
