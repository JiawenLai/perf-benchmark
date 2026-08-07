# 16 — Bind post-processing to Result Projections

**What to build:** Make reports, exports, and remote synchronization independent Post-process Executions against one identified Result Projection.

**Blocked by:** 14 — Publish versioned Result Projections; 15 — Add copy-on-write result schema migration.

**Status:** ready-for-agent

- [ ] Every report, export, and sync execution references an exact Result Projection identity rather than only a Run.
- [ ] Each execution records kind, implementation identity, normalized configuration, status, sanitized diagnostics, and artifact identity when applicable.
- [ ] Repeated delivery creates an independent auditable execution and does not overwrite a prior attempt.
- [ ] Post-process failure or retry never changes completed Run or Result Projection status.
- [ ] Two coexisting formula-version projections can reproduce their respective reports and exports.
- [ ] Outbox and remote delivery uniqueness are projection-specific rather than Run-wide.
