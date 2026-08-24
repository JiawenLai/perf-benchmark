# 08 — Bounded Prepared Workload Materialization

**What to build:** Make Prepared Workload Materialization consume a frozen Selection and own protocol capability checks, token counting, media/context preparation, bounded staging, atomic publication, cleanup, and sanitized diagnostics.

**Blocked by:** 07 — Frozen Selection handoff

**Status:** resolved

- [ ] Materialization processes candidates in bounded batches without memory growth tied to total Selection size.
- [ ] Protocol capability checks, token counting, media localization, and context preparation occur behind the materialization seam.
- [ ] Staging artifacts are published atomically only after complete materialization.
- [ ] Cancellation and failure clean incomplete staging artifacts and retain redacted diagnostics.
- [ ] Published Prepared Workload contains complete Execution Sequences and required localized media.
- [ ] Selection identity, order, rank allocation, selected count, and selected-ID hashes remain unchanged.
- [ ] Materializer tests use frozen Selection fixtures and do not depend on DuckDB private cursors.

## Answer

Prepared Workload materialization consumes only the frozen Selection rank stream, keeps protocol,
token, media, context, staging, atomic publication, and cleanup ownership in the materializer, and
retains bounded candidate/record buffers. Artifact completeness, cancellation cleanup, identity
preservation, and large-input memory tests pass through public selection/materialization seams.
