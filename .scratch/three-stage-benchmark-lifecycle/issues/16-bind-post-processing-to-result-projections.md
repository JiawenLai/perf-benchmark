# 16 — Bind post-processing to Result Projections

**What to build:** Make reports, exports, and remote synchronization independent Post-process Executions against one identified Result Projection.

**Blocked by:** 14 — Publish versioned Result Projections; 15 — Add copy-on-write result schema migration.

**Status:** resolved

- [x] Every report, export, and sync execution references an exact Result Projection identity rather than only a Run.
- [x] Each execution records kind, implementation identity, normalized configuration, status, sanitized diagnostics, and artifact identity when applicable.
- [x] Repeated delivery creates an independent auditable execution and does not overwrite a prior attempt.
- [x] Post-process failure or retry never changes completed Run or Result Projection status.
- [x] Two coexisting formula-version projections can reproduce their respective reports and exports.
- [x] Outbox and remote delivery uniqueness are projection-specific rather than Run-wide.

## Answer

Added projection-specific Post-process Executions and delivery outbox identities. Report/export/sync
attempts record projection id, kind, implementation, normalized config, independent status and artifact
hash without mutating Run or projection status. Application reporters and exporters now run through
this journal, and remote deliveries are keyed by projection rather than only Run.
