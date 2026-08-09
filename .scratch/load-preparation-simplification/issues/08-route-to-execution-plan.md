# 08 — Freeze the Preparation Route into the Execution Plan

**What to build:** Carry the one resolved Preparation Route through Workload Preparation and expose its immutable decisions in the resulting Execution Plan without rediscovery.

**Blocked by:** 02 — Freeze One Profile Binding.

**Status:** resolved

- [x] `WorkloadPreparer.prepare` owns Route resolution and passes the resolved value to every preparation step.
- [x] Tokenizer requirement, Profile capability validation, cache lookup, Dataset Preparation, and provenance use the same Route.
- [x] Prepared Dataset acquisition no longer accepts or ignores an unrelated runtime component graph.
- [x] The Execution Plan identifies its Prepared Dataset, Selection, Prepared Workload, Route output kind, and preparation bindings without retaining live Plugin instances.
- [x] A high-level test proves Route/Profile discovery occurs once and no source data is reopened after Prepared Dataset publication.
- [x] Cancellation and failure still release partially acquired preparation resources.

## Answer

`WorkloadPreparer.prepare` now computes tokenizer demand from the frozen Profile binding,
resolves resources, then freezes one final Route carrying the resolved tokenizer through cache,
Dataset Preparation, provenance, and the immutable Execution Plan. Prepared Dataset acquisition
accepts only that Route; the plan exposes artifact identities, final canonical input kind, and a
deeply immutable preparation binding without retaining live Profile instances. Failure cleanup
removes run-scoped Prepared Dataset, Selection, and Prepared Workload artifacts, including
cancellation during threaded acquisition. High-level tests verify one Profile discovery, one source
read even after bounded feed handoff, generated Route immutability, and resource cleanup.

Verification: `uv lock --check` passed; `uv run ruff check perf_benchmark tests` passed;
`uv run python -m compileall -q perf_benchmark` passed; focused Ticket 08 tests passed; full
non-E2E suite passed (`1013 passed, 1 skipped`), with only the opt-in large-data memory gate
skipped; and `git diff --check` passed. Standards and Spec reviews against `9638905` found no
remaining actionable findings after remediation.
