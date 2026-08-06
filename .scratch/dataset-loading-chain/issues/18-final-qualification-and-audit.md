# 18 - Final qualification and audit

**What to build:** Execute the full functional, performance, memory, supply, provenance, and code-review audit against anonymized fixtures and the external SWE-bench acceptance directory.

**Blocked by:** 17 - Contract legacy paths and documentation.

**Status:** complete

- [x] CI fixture covers string/array content, media references, optional fields, equal timestamps, and out-of-order workers.
- [x] External 9,600-file SWE-bench data completes hash, load, Normalize, Orderer, Selector, and feed with no rejected rows.
- [x] Two independent cache-miss runs produce identical source identity, selected IDs, ranks, schema, and provenance.
- [x] Linux cgroup `memory.max=512 MiB` stays below steady `memory.current=460 MiB`; the 8-worker reference path completes within ten seconds.
- [x] Supply staircase and ten-second calibration gates pass; growth tests prove bounded memory invariants.
- [x] Lock checks, Ruff, compileall, non-E2E tests, code-size/import gates, diff checks, and code review are green.
