# 03 — Make LoadEngine the sole Runtime scheduling authority

**What to build:** Route every prepared Trial through one frozen Runtime-facing scheduling input and
make `LoadEngine.run_trial` the only owner of scheduling state and lifecycle transitions. Runtime must
consume a frozen Workload interpretation and private Component decisions without reading raw config,
resolving a replacement Plugin, or allowing Policies to mutate Runtime state.

**Blocked by:** 02 — Assemble complete Workloads with private Components

**Status:** ready-for-agent

- [ ] Scheduling resolution creates private Policy instances once from frozen Workload input and produces a bounded Runtime-facing policy identity.
- [ ] `LoadEngine.run_trial` owns clock, queues, timers, Session/Turn state, Logical Request and Attempt identity, retries, cancellation, drain, terminalization, and cleanup for every Workload mode.
- [ ] Policy decisions cross the boundary only as typed commands; applied state transitions emit immutable Chassis Host Events.
- [ ] Independent request and Session executions use the same Runtime lifecycle and preserve their existing terminal semantics.
- [ ] Output Chunk remains a Protocol response event and may affect Attempt cancellation without becoming a scheduler or third Runtime level.
- [ ] Runtime tests cover frozen-input behavior, isolated policy instances, deterministic randomness, command/event ordering, retry identity, cancellation precedence, bounded cleanup, and concurrent request isolation.
