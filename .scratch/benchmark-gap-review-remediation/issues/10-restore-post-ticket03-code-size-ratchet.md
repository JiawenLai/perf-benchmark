# 10 - Restore the post-ticket-03 code-size ratchet

**What to build:** Consolidate preparation composition, allocation layout, and diagnostics parsing
without removing exact fixed-workload validation or server diagnostics behavior.

**Blocked by:** 03 - Prepare an exact fixed-workload plan before target I/O.

**Status:** pending

- [ ] Delete at least 348 AST-normalized production lines relative to ticket 03.
- [ ] Restore production/core+engine+application/datasets/protocols/config+CLI gates to
      `11971/4761/2786/698/894` or lower.
- [ ] Keep the ticket 03 application tests for zero target I/O on supply failure, ratio warmup,
      repetition allocation, deferred tokenizer resolution, metrics probing, and manifest hashes.
- [ ] Do not remove persisted request/session/trial facts, metric fields, or prepared artifact
      identity to meet the size target.
- [ ] Run the complete non-E2E suite, Ruff, compileall, `uv lock --check`, and diff checks.
