# 13 — Verify the exact canonical result schema

**What to build:** Reopening a result database verifies the complete canonical SQLite structure, so the
supported schema identity corresponds to one exact set of tables, columns, constraints, and indexes and
an incompatible database fails before mutation.

**Blocked by:** None — can start immediately after explicit user confirmation of the SQLite schema
validation contract.

**Status:** resolved

- [x] Canonical verification covers table identity, ordered column names and types, nullability, defaults,
  primary keys, unique constraints, foreign keys, and application indexes.
- [x] A canonical database reopens idempotently without any schema or fact mutation.
- [x] Each representative constraint or index mismatch fails explicitly before application tables,
  metadata, or user facts are changed.
- [x] Historical schema upgrades remain unsupported and no migration path is introduced.
- [x] Focused public result-store tests, Ruff, compile checks, and diff checks pass.

## Resolution

Schema identity is now `perf-benchmark-results-v2`. Reopen compares the exact SQLite master structure
created by the canonical DDL before mutation, covering tables, ordered columns, constraints, table flags,
and application indexes. Historical upgrades remain unsupported.
