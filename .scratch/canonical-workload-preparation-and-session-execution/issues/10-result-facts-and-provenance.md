# 10 — Persist Result Facts and preparation provenance

**What to build:** Give result consumers complete, payload-free facts for every prepared population, frozen selection, allocated Sequence, Session, Logical Request, and Attempt while restricting SQLite to final benchmark facts and removing obsolete Selection artifact identity.

**Blocked by:** 03 — Select before materialization and freeze Trial Allocation; 04 — Publish a unified Prepared Workload and bounded Feed; 07 — Maintain the Active Session Window and exhaustion lifecycle; 08 — Unify Ready Session Selection and reselection; 09 — Build the on-demand Candidate Token Index

**Status:** ready-for-agent

- [ ] Final SQLite facts retain Run, Trial, Session, Logical Request, Attempt, arrival/lifecycle, metrics, projections, exports, synchronization, and sanitized diagnostics.
- [ ] Trial facts preserve Prepared Dataset identity, Workload View, Selection ID/policy/demand, selected identity hash, Prepared Workload identity, Trial Allocation hashes, Context mode, and Scheduling Facts.
- [ ] Population provenance includes source, accepted, rejected, Request Projection, Source Session, Executable Session, eligible, selected, and Trial Session Supply counts.
- [ ] Session facts distinguish active admission, Waiting, Running, Turn dispatch, completion/failure, replacement, and supply exhaustion without introducing a runtime User Key identity.
- [ ] Request View facts retain source Session lineage only as diagnostics and never report it as allocated or active Request population.
- [ ] Obsolete Selection artifact location and identity fields are removed from core models, ingestion, reports, projections, exports, and schema; old result schemas are not migrated or accepted through fallback.
- [ ] Result Processing derives projections and reports from Persisted Run Facts without reopening Prepared Dataset, Prepared Workload, Candidate Token Index, or source payloads.
- [ ] Schema, ingestion, projection, export, reporting, redaction, and complete/partial-run tests verify traceability and prevent payload or credential persistence.
