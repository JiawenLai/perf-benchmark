# 13 — Extract the async LoadExecutor

**What to build:** Put request traffic behind one async application interface whose success means all execution facts and terminal states are durable.

**Blocked by:** 12 — Extract the async WorkloadPreparer.

**Status:** resolved

- [x] LoadExecutor consumes only an Execution Plan reference plus runtime credentials needed to construct the Protocol client.
- [x] Run identity exists before the first benchmark Attempt, and issued Trial plans and allocations are persisted before execution.
- [x] Warmup and measured phases consume only Trial-scoped Prepared Workload feeds, with Protocol wire encoding at dispatch.
- [x] Bounded fact ingestion is critical: ingestion failure prevents successful Trial and Run completion even after target responses arrived.
- [x] Success requires admission stop, terminal-state settlement, Feed and stream closure, fact-queue drain, and durable Trial and Run terminal states.
- [x] Interrupted execution retains partial audit facts but retry creates a new Run identity rather than resuming in place.
- [x] Persisted Run Facts exclude prompts, response bodies, credentials, authorization headers, and media bytes.

## Answer

Added async `LoadExecutor.execute(LoadExecutionIntent)`. Its public input is the frozen Execution Plan,
Preparation success identity, and runtime credentials. Existing phase execution remains behind this
boundary: it creates the durable Run before Attempts, consumes only Prepared Workload feeds, performs
wire encoding at dispatch, treats bounded fact ingestion as critical, interrupts durably on failure,
and closes clients/feeds before reporting success.
