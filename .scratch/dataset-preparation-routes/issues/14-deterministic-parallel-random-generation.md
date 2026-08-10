# 14 - Deterministic Parallel Random Generation

**What to build:** Parallelize all random Routes with bounded stable ordinal batches while preserving byte-
for-byte canonical output and order across worker counts.

**Blocked by:** 10 - Tokenizer-random Canonical Generation; 11 - Text-token-random Canonical Text Route;
12 - Independent Empirical-random Model; 13 - Session Empirical-random Generation.

**Status:** ready-for-agent

- [ ] The chassis-owned Random Generator dispatches bounded ordinal batches to a process pool.
- [ ] Each worker initializes its tokenizer once and respects CPU, Dataset memory, and in-flight batch bounds.
- [ ] Each independent unit and complete Session derives random state from global seed plus stable unit
      ordinal, never worker index or shared mutable RNG.
- [ ] Text-token windows and empirical samples are deterministic functions of their stable ordinals.
- [ ] Results merge in ordinal order regardless of worker completion order.
- [ ] One-worker and multi-worker runs produce identical canonical output, facts, and order.
- [ ] Worker initialization or execution failure rolls back the preparation and releases worker resources.
