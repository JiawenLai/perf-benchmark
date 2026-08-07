# 13 — Extract the async LoadExecutor

**What to build:** Put request traffic behind one async application interface whose success means all execution facts and terminal states are durable.

**Blocked by:** 12 — Extract the async WorkloadPreparer.

**Status:** ready-for-agent

- [ ] LoadExecutor consumes only an Execution Plan reference plus runtime credentials needed to construct the Protocol client.
- [ ] Run identity exists before the first benchmark Attempt, and issued Trial plans and allocations are persisted before execution.
- [ ] Warmup and measured phases consume only Trial-scoped Prepared Workload feeds, with Protocol wire encoding at dispatch.
- [ ] Bounded fact ingestion is critical: ingestion failure prevents successful Trial and Run completion even after target responses arrived.
- [ ] Success requires admission stop, terminal-state settlement, Feed and stream closure, fact-queue drain, and durable Trial and Run terminal states.
- [ ] Interrupted execution retains partial audit facts but retry creates a new Run identity rather than resuming in place.
- [ ] Persisted Run Facts exclude prompts, response bodies, credentials, authorization headers, and media bytes.
