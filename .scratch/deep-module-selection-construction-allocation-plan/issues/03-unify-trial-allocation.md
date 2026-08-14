Status: complete
Type: task
Blocked by: 01-delete-parallel-selection

# Unify Trial Allocation

Use one stateful Trial Allocation owner for fixed and adaptive demand. Expose `open(...)` and `claim(...)` so
Adaptive Search supplies only the next demand. Keep Pool cursor/pass, reuse/disjoint grouping, cycle/fail
exhaustion, complete Sequence demand, envelope checks, rank ranges, and hashes in Trial Allocation.

Acceptance:
- Fixed and adaptive focused tests share the same claim contract and assertions.
- Adaptive code no longer mutates allocation cursor or rank ownership directly.
- Warmup/measured ordering, exhaustion, reuse/disjoint, ranges, and hashes remain deterministic.
