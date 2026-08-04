# 06 — Deepen Prepared Dataset lifecycle for offline commands

**What to build:** Migrate normalize, stats, and generation-profile commands to one scope-owned Prepared Dataset lifecycle, so offline callers consume frozen facts without pipeline/config release bookkeeping.

**Blocked by:** 04 — Complete the Tokenizer Runtime Artifact acquisition slice; 05 — Complete the Dataset Runtime Artifact acquisition slice.

**Status:** resolved

- [x] Establish the Prepared Dataset lifecycle scope at the highest application seam.
- [x] Migrate normalize, stats, and generation-profile flows to acquire and release through the scope.
- [x] Preserve Prepared Dataset freeze, read-only consumption, streaming output, and atomic output publication behavior.
- [x] Preserve reuse cache retention and run-scoped deletion semantics.
- [x] Make cleanup idempotent and observable; preserve primary-error precedence when cleanup also fails.
- [x] Add lifecycle behavior tests for success, preparation failure, output failure, cleanup failure, cancellation, and repeated cleanup.
- [x] Remove offline callers’ pipeline/config triple handling, direct release calls, and private lifecycle tests.

## Answer

Normalize, stats, and generation-profile now acquire one scope-owned Prepared Dataset and never hold
pipeline/config release bookkeeping. The scope owns an idempotent cleanup closure, exposes typed
cleanup diagnostics, preserves primary errors, and releases on cancellation. Frozen read-only use,
streaming/atomic outputs, and reuse versus run-scoped policies remain unchanged. Focused lifecycle,
offline, and application tests report 79 passed with Ruff, compileall, and diff checks passing.
