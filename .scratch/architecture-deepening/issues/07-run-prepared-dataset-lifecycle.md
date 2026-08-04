# 07 — Deepen Prepared Dataset lifecycle for the Run path

**What to build:** Migrate the complete benchmark Run to the same Prepared Dataset lifecycle scope, keeping the frozen snapshot alive through trial assembly, model preflight, all trials, reporting, and post-process work.

**Blocked by:** 06 — Deepen Prepared Dataset lifecycle for offline commands.

**Status:** resolved

- [x] Wrap the Run path with the scope-owned Prepared Dataset lifecycle.
- [x] Preserve the existing ordering from preparation through trial assembly, model preflight, trial execution, result loading, reporters, exporters, and remote synchronization.
- [x] Preserve deferred tokenizer resolution and all prepared/selection identity facts.
- [x] Preserve reuse and run-scoped release behavior across success, execution failure, cancellation, and post-process failure.
- [x] Verify cleanup does not replace the primary Run error and remains observable when it fails.
- [x] Remove Run-path pipeline/config bookkeeping and direct release calls.
- [x] Add public Run lifecycle tests using temporary prepared data and existing application behavior tests as prior art.

## Answer

The full Run now acquires one Prepared Dataset scope before Trial assembly and releases it only after
preflight, execution, projection, reporters, exporters, and result sinks return or fail. Primary
exceptions are passed explicitly across the blocking cleanup boundary. Public Run tests cover
success, preflight failure, cancellation, run-scoped deletion, and post-run behavior; 80 focused
tests pass with Ruff, compileall, and diff checks.
