# 17 — Extract the async ResultProcessor

**What to build:** Put projection and identified post-processing behind one async application interface that consumes only self-contained Persisted Run Facts.

**Blocked by:** 14 — Publish versioned Result Projections; 16 — Bind post-processing to Result Projections.

**Status:** ready-for-agent

- [ ] ResultProcessor accepts a Persisted Run Facts reference and frozen Projection Contract, never preparation or runtime payload objects.
- [ ] Projection work uses bounded fact queries and owns its blocking workers, cancellation, transaction, and sanitized failure translation.
- [ ] Successful processing returns exactly one immutable Result Projection reference.
- [ ] Report, export, and sync can be invoked independently against that projection.
- [ ] Reprojection, reporting, and export succeed after Prepared Dataset, Selection, Prepared Workload, and Prepared Media Store have been deleted.
- [ ] Prompt, response, credentials, headers, and media bytes are neither required nor exposed.
