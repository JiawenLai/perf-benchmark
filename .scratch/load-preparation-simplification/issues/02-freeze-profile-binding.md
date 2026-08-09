# 02 — Freeze One Profile Binding

**What to build:** Resolve each explicitly selected Profile once into one immutable binding that is consumed consistently by Route validation, Dataset Preparation, cache reuse, and execution planning.

**Blocked by:** 01 — Require Explicit Dataset Profiles.

**Status:** resolved

- [x] Profile discovery and resolution occur once for one Preparation invocation.
- [x] The binding retains Profile name, version, Slot contract version, capabilities, and strictly validated settings.
- [x] Binding settings and capabilities are deeply immutable.
- [x] Every source-backed Route validates that its binding fills the Profile Slot.
- [x] Route validation, cache identity, preparation execution, and capability checks consume the same binding rather than rediscovering it.
- [x] Tests prove an external catalog cannot produce different Profile definitions within one Preparation invocation.

## Answer

`WorkloadPreparer.prepare` now resolves one explicit Profile into a deeply frozen
`ResolvedSlotBinding` before tokenizer, Route, cache, or runtime-component planning.
The exact binding is carried through Dataset Preparation and the immutable Execution
Plan, then reused by Load Execution without catalog discovery. Binding construction
strictly validates Profile settings, freezes nested settings and capability containers,
and every source-backed Route verifies the Profile Slot. Prepared Dataset cache identity
now includes the frozen Profile name, version, Slot contract version, and settings.

Verification: `uv run pytest -q --ignore=tests/e2e` (970 passed, 1 skipped), focused
Profile/Route/cache/application tests (143 passed), `uv lock --check`,
`uv run ruff check perf_benchmark tests`, `uv run python -m compileall -q perf_benchmark`,
and `git diff --check`.
