# 05 — Harden Profile Lifecycle and Failure Boundaries

**What to build:** Make external Profile construction, normalization, validation, cleanup, and failure reporting safe and predictable for one Preparation Execution.

**Blocked by:** 03 — Establish the Profile Arrow Host Contract.

**Status:** resolved

- [x] Discovery validates Definition identity, version, capabilities, strict settings model, and normalizer factory before source I/O.
- [x] Each Preparation Execution creates at most one normalizer instance per frozen binding and closes it after use.
- [x] Profile outputs are checked against declared input kinds, media kinds, unit kinds, and rejection capability.
- [x] Cleanup registration starts immediately after resource creation and all cleanup callbacks run even when one fails.
- [x] Cleanup failures remain secondary diagnostics and never replace the primary preparation error.
- [x] Failure facts retain stage, stable error code, Profile identity, and a sanitized summary without source payload.
- [x] Conformance tests exercise invalid external definitions, invalid settings, bad outputs, primary failure plus cleanup failure, and successful cleanup.

## Answer

Profile discovery now rejects invalid identities, versions, capability declarations, settings
models, entry points, settings, and factory products before source I/O with stable sanitized Profile
failure facts. Each source preparation instantiates one normalizer, registers cleanup immediately,
validates every canonical output against declared input, media, unit, and rejection capabilities,
runs every cleanup callback, and preserves cleanup failures as aggregated secondary diagnostics.
Incompatible pre-Ticket-05 Preparation Execution databases fail explicitly without migration or
fallback, and persisted failures retain code, stage, Profile identity, and payload-free summaries.

Verification: `uv lock --check` resolved 74 packages; `uv run ruff check perf_benchmark tests`
passed; `uv run python -m compileall -q perf_benchmark` passed; focused Ticket 05 tests passed
(`110 passed in 3.13s`); `uv run pytest -q --ignore=tests/e2e` passed (`1008 passed, 1 skipped in
101.25s`), with only the opt-in 100k/1m/2m memory gate skipped because
`PERF_RUN_LARGE_DATA_TESTS=1` was not set; and `git diff --check` passed. Two-axis review against
`00b957b` initially found three Standards and four Spec issues; every finding was remediated, and
both final re-reviews reported no actionable findings.
