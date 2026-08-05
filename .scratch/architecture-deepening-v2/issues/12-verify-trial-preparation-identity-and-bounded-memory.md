# 12 - Verify Trial Preparation Identity and Bounded Memory

**What to build:** Prove the unified `Trial Preparation` workflow preserves identity, cohort
separation, shortfall diagnostics, and bounded memory across increasing prepared dataset sizes.

**Blocked by:** 10 - Route Single and Fixed Trial Preparation Through One Workflow; 11 - Route Adaptive and Length-Pair Preparation Through the Workflow.

Status: resolved

- [x] Same source/config/seed produces the same Selection and Allocation identity.
- [x] Warmup Units never overlap Measured Units, including adaptive claims and repeated Trials.
- [x] Allocation facts retain counts, rank references, allocation hash, and unit-ID hash.
- [x] Preparation RSS/high-water is independent of prepared dataset staircase size.
- [x] Architecture tests reject a second demand or allocation workflow.

## Answer

Public preparation tests verify deterministic hashes, cohort exclusion, complete rank facts, disk-backed
selection, and bounded preparation. Private adaptive allocation tests were retired.
