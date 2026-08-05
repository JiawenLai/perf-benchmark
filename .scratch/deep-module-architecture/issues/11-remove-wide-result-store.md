# 11 — Remove the wide result-store facade

**What to build:** Complete the persistence refactor by migrating every internal caller to the canonical connection authority, fact ingestion/lifecycle, Trial projection, or Post-process Execution capability and deleting the permanent wide result-store facade.

**Blocked by:** 09 — Project Trials atomically with bounded memory; 10 — Separate Post-process Execution lifecycle.

Status: resolved

- [x] Application execution depends only on the focused lifecycle, ingestion, and Trial projection capabilities it uses.
- [x] Export and remote sync depend only on focused query and Post-process Execution capabilities.
- [x] Reports and comparison readers continue to consume persisted facts without gaining mutation responsibilities.
- [x] The wide result-store class and any facade that merely forwards its complete method surface are removed from production code.
- [x] No caller reconstructs schema, connection policy, projection ordering, or Post-process Execution transitions independently.
- [x] SQLite schema, table and column semantics, formula version, metric values, reports, exports, remote sync, and outbox behaviour remain unchanged.
- [x] Existing result, report, export, sync, MySQL-substitute, and application integration tests pass through focused seams.
- [x] Production AST/code-size remains at or below the architecture-refactor baseline after the old facade is removed.

## Answer

Implemented in the canonical runtime-state, scheduling, workload-feed, fact-ingestion,
projection, and Trial phase modules. Focused contract and architecture tests cover the ticket;
blocking prepared-data access stays behind the async feed thread boundary.
