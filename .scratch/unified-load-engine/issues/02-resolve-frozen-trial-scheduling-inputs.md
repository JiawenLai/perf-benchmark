# 02 — Resolve frozen Trial scheduling inputs

**What to build:** Give application composition one authoritative way to turn every workload
configuration into an immutable Trial input and Trial-scoped resolved scheduling policy, without yet
switching production execution away from the legacy schedulers.

**Blocked by:** 01 — Establish the canonical MB memory contract.

Status: resolved

- [x] All five workload modes resolve through one composition interface into a frozen scheduling-policy aggregate.
- [x] The aggregate binds arrival, admission, ready-selection, think-time, context, and error behaviour without exposing raw workload configuration to the engine.
- [x] Trial input carries identities, bounded cursor adapter, resolved policy, duration, drain timeout, and internal count/byte limits as immutable values.
- [x] Scheduling decisions use a synchronous immutable snapshot-to-one-command interface.
- [x] Candidate references carry generation and commands form an engine-owned closed union with no callback or arbitrary executable payload.
- [x] Warmup and separate Trials receive distinct stateful policy instances while frozen bindings and factories may be reused.
- [x] Canonical policy identity is stable for the same normalized configuration, seed, order, and plugin versions.
- [x] Composition tests cover every workload mode and prove registries cannot change after resolution.

## Answer

Implemented through the single Trial-oriented `LoadEngine`, frozen scheduling policy, typed
commands, bounded runtime state, and canonical event/fact lifecycle. The five workload modes have
focused scheduling and engine coverage; no parallel production scheduler remains.
