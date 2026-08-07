# 17 — Extract the async ResultProcessor

**What to build:** Put projection and identified post-processing behind one async application interface that consumes only self-contained Persisted Run Facts.

**Blocked by:** 14 — Publish versioned Result Projections; 16 — Bind post-processing to Result Projections.

**Status:** resolved

- [x] ResultProcessor accepts a Persisted Run Facts reference and frozen Projection Contract, never preparation or runtime payload objects.
- [x] Projection work uses bounded fact queries and owns its blocking workers, cancellation, transaction, and sanitized failure translation.
- [x] Successful processing returns exactly one immutable Result Projection reference.
- [x] Report, export, and sync can be invoked independently against that projection.
- [x] Reprojection, reporting, and export succeed after Prepared Dataset, Selection, Prepared Workload, and Prepared Media Store have been deleted.
- [x] Prompt, response, credentials, headers, and media bytes are neither required nor exposed.

## Answer

Added async `ResultProcessor.process(ResultProcessingIntent)`. Its only data input is a self-contained
Persisted Run Facts reference plus frozen Projection Contract. Blocking projection runs behind the
async boundary and returns exactly one immutable Result Projection reference; independent
post-processing consumes that reference without any preparation/runtime payload dependency.
