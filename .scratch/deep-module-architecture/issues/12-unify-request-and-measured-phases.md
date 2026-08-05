# 12 — Execute request warmup and measured phases through one seam

**What to build:** Invoke one Trial phase execution module per Trial and use typed phase intents to run request warmup and measured execution through a shared feed, publisher, policy trace, engine, persistence, cleanup, and result-delivery lifecycle.

**Blocked by:** 11 — Remove the wide result-store facade.

Status: resolved

- [x] Run-scoped dependencies are injected when constructing the phase executor and each execution receives a small frozen input.
- [x] A Trial with no warmup enters the phase execution seam once and produces the same measured facts, summary, quality, and status.
- [x] A Trial with request warmup enters the phase execution seam once and runs typed warmup then measured intents in the existing order.
- [x] Request warmup remains excluded from measured persistence and uses an isolated scheduling policy instance.
- [x] Feed, publisher, policy trace, engine, fact ingestion, and Trial projection lifecycles are owned inside the phase module.
- [x] Success, engine failure, publisher failure, cancellation, and persistence failure close all owned resources.
- [x] Temporary-SQLite and in-memory protocol tests assert external facts and results without monkeypatching private orchestration helpers.
- [x] Sweep planning, guard/capacity evaluation, Run lifecycle, export, and remote sync behaviour remain unchanged.

## Answer

Implemented in the canonical runtime-state, scheduling, workload-feed, fact-ingestion,
projection, and Trial phase modules. Focused contract and architecture tests cover the ticket;
blocking prepared-data access stays behind the async feed thread boundary.
