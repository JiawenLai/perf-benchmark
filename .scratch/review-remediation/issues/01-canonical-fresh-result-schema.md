# 01 — Canonical fresh result schema

**What to build:** A newly created result database has one exact canonical schema, while an existing non-empty incompatible database fails before it is modified. Historical result-database upgrades are not supported.

**Blocked by:** None — can start immediately.

**Status:** resolved

- [x] An empty result path creates the complete canonical Run, Trial, Logical Request, Attempt, Session, metric, outbox, and Post-process Execution schema.
- [x] Reopening a canonical result database is idempotent and verifies its schema identity.
- [x] A non-empty incompatible SQLite database fails before application tables or schema metadata are added, dropped, or rewritten.
- [x] Historical migration fixtures and upgrade claims are removed from the supported contract and current documentation.
- [x] Focused schema/result-store tests, Ruff, and compile checks pass.

## Resolution

The result store now creates one canonical schema identified by `perf-benchmark-results-v1`, verifies
that identity and the complete column contract when reopening it, and rejects an incompatible non-empty
database without mutation. Historical upgrade tests were replaced by fresh-schema behaviour tests.
Focused result, report, sync, and diagnostics coverage passed (33 tests), together with Ruff and
compileall.
