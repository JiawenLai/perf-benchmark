# 09 — Move allocation and scheduling fact append behind Run Provenance

**What to build:** Make allocation and scheduling facts append through Run Provenance, so initial and later Run facts share one canonical representation while SQLite persistence retains transaction ownership.

**Blocked by:** 08 — Deepen Run Provenance construction and canonical identity.

**Status:** resolved

- [x] Add controlled Run Provenance operations for allocation and scheduling fact append.
- [x] Migrate results ingestion and application call sites away from direct manifest mutation.
- [x] Preserve allocation hashes, selection identities, scheduling policy facts, warmup/measured distinctions, ordering, and contract versions.
- [x] Preserve transaction boundaries, persistence failure behavior, Run/Trial statuses, and canonical result schema.
- [x] Verify appended facts remain available to resume comparison, reports, diagnostics, and projection consumers.
- [x] Remove ingestion’s duplicated manifest mutation rules and private resume-identity knowledge.
- [x] Add temporary-SQLite integration tests covering initial construction, append ordering, resume, failure, and redaction.

## Answer

`RunProvenance` now owns controlled allocation and scheduling fact append operations. Results ingestion retains SQLite connection and transaction ownership while loading and storing the immutable provenance value through small private persistence helpers. The integration coverage in `tests/test_architecture_deepening.py`, together with the existing ingestion, result-store, and repetition suites, verifies ordering, resume compatibility, and persisted facts.

Verification: `65 passed` across the ticket 09 focused suites; Ruff, compileall, and `git diff --check` passed.
