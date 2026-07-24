# 14 — Persist distinct demand and execution metrics

**What to build:** Offered, Admitted, Rejected, Expired, Attempt, Retry, and Unmet Permit counts remain
separate durable facts and metrics from runtime through local reports, exports, and remote projections,
so demand loss is never conflated with protocol reliability.

**Blocked by:** 10 — Preserve one Logical Request across retries; implementation also requires explicit
user confirmation of metric, persistence, and report semantics.

**Status:** resolved

- [x] Each required count has one documented definition and is accumulated directly from its authoritative
  lifecycle or arrival fact rather than inferred from unrelated totals.
- [x] Rejected, Expired, and Unmet Permit counts remain excluded from HTTP failure counts.
- [x] Local result facts and versioned metric points retain all required counts for later recomputation.
- [x] Console, exported reports, and remote projections expose the same values without discarding the
  underlying facts.
- [x] Retry scenarios demonstrate one offered Logical Request, multiple Attempts, and the correct separate
  retry count.
- [x] Focused runtime, reducer, store, report, and remote-projection tests pass together with Ruff, compile
  checks, and diff checks.

## Resolution

Offered, Admitted, Rejected, Expired, Attempt, Retry, and Unmet Permit counts now remain distinct from
typed events through SQLite facts, versioned metric points, diagnostics, console/exports, and MySQL
projection. `arrival_facts` preserves unmet permits; `total` remains an offered compatibility alias.
