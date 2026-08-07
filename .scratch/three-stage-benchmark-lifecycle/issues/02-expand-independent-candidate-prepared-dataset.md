# 02 — Expand the Independent Candidate Prepared Dataset

**What to build:** Prepare an independent-request dataset into a versioned, Selection-independent candidate universe while preserving the existing runnable path during migration.

**Blocked by:** 01 — Persist stage outcomes and Preparation Executions.

**Status:** resolved

- [x] The complete Dataset Selection Scope is loaded, normalized, and validated before Selection.
- [x] Prepared Dataset stores complete Canonical Workload Records plus stable independent Workload Candidate identities and record membership.
- [x] An invalid record outside the ranks a later policy would choose still fails preparation.
- [x] Later candidate inspection and materialization can run without reopening or reinterpreting the raw source.
- [x] The new prepared schema is versioned, bounded or disk-backed, and can coexist temporarily with the current production representation while callers migrate.

## Answer

Implemented a disk-backed `canonical-workload-v2 / sqlite` Prepared Dataset containing complete
Canonical Workload Records, stable one-record independent Workload Candidates, ordered membership,
preparation facts, and bounded rejection diagnostics. The SQLite artifact embeds and validates its
schema identity, supports inspection after the raw source is removed, publishes only after full-scope
normalization succeeds, and atomically replaces an existing v2 database without deleting the previous
artifact first.

Candidate publication does not write request-ready workload units or turns before Selection. The
legacy `canonical-workload-v1 / jsonl` store remains readable for Session and migrating callers, while
new independent preparation uses `PreparedDatasetStore`; cache lookup reconstructs the correct reader
identity for either representation. Architecture flow and sequence diagrams document the migration
boundary and embedded identity.

Verification: 25 focused preparation/generation/cache tests pass; the bounded-compatibility subset
passes (`15 passed`); Ruff and `compileall` pass. The final full suite reached `1033 passed, 23 failed,
5 skipped`. The remaining failures reproduce fixed-point code-size/import-boundary debt and an E2E
CLI installation mismatch, outside this ticket.
