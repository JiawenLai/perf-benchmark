# 06 — Derive Fixed Sweep and warmup demand

**What to build:** Make fixed Sweeps derive one authoritative Selection Demand and frozen warmup/measured allocations before materializing one Prepared Workload shared by their Trials.

**Blocked by:** 04 — Select and materialize Independent workloads; 05 — Select and materialize Conversation workloads.

**Status:** resolved

- [x] Trial descriptions, warmup, measured count, concurrency multiplier, and reuse/disjoint rules produce one demand authority.
- [x] Warmup Units and Measured Units satisfy the frozen Run-wide isolation and reuse rules.
- [x] A final shortfall fails before heavy materialization or target benchmark traffic.
- [x] Multiple Trials sharing one Selection reuse one Prepared Workload through distinct immutable rank windows.
- [x] Selection and allocation identities record the effective demand and Candidate hashes needed for audit.

## Answer

Fixed Sweep demand is derived once by `SelectionAllocator` from frozen Trial descriptors, warmup
demands, measured count or concurrency multiplier, and reuse/disjoint allocation rules. It computes
the finite Selection requirement before Selection materialization, rejects exact shortfalls before
network traffic, then freezes warmup/measured rank windows with per-window Candidate hashes and one
allocation hash.

All Trials in one fixed Sweep group retain the same Selection and selection-specific Prepared Workload
reference while consuming distinct immutable rank windows. The focused allocation and fixed-Sweep
acceptance suite passes (13 tests).
