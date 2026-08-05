# 08 — Separate persisted fact ingestion and lifecycle

**What to build:** Route Run and Trial lifecycle plus typed runtime events through a focused persisted-fact ingestion module backed by the canonical SQLite schema and connection authority, while preserving bounded asynchronous writes and every existing fact.

**Blocked by:** 07 — Feed Session Turns and contract raw cursor ownership.

Status: resolved

- [x] One canonical authority continues to initialize and connect to the exact existing SQLite schema.
- [x] Run begin/complete/fail and Trial begin/fail lifecycle operations use focused lifecycle capabilities rather than a wide store interface.
- [x] Logical Request, Attempt, Permit, Session, scheduling, and diagnostic events are ingested with unchanged values and relationships.
- [x] Warmup facts remain excluded from measured result facts according to the existing phase rules.
- [x] The asynchronous writer remains bounded by its configured queue and batching limits and propagates writer failures explicitly.
- [x] Start, flush, close, cancellation, and writer-failure paths leave no running worker or uncommitted event batch.
- [x] Temporary-SQLite tests verify exact persisted facts, statuses, IDs, terminal outcomes, retry counts, and queue high-water behaviour.
- [x] Schema, formula version, reports, projection results, and Post-process Execution behaviour are unchanged in this ticket.

## Answer

Implemented in the canonical runtime-state, scheduling, workload-feed, fact-ingestion,
projection, and Trial phase modules. Focused contract and architecture tests cover the ticket;
blocking prepared-data access stays behind the async feed thread boundary.
