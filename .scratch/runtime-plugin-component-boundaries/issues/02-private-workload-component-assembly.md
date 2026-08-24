# 02 — Assemble complete Workloads with private Components

**What to build:** Make every built-in Workload Plugin return a complete, typed workload compilation
that owns its private arrival, admission, ready-selection, think-time, context, error, retry, and
warmup behavior. Trial and warmup planning must be assembled from the frozen Workload output rather
than read from PluginGraph Slots.

**Blocked by:** 01 — Establish the public Workload Plugin and PluginGraph contract

**Status:** ready-for-agent

- [ ] Fixed-concurrency, request-rate, historical-replay, fixed-active-sessions, and session-request-rate each produce a complete typed Workload Host Contract.
- [ ] Workload Plugin configuration is the sole configuration root for mode-specific Policy defaults and validation.
- [ ] Private Policy and planner registries are used only during Workload construction and are never independently activated or exposed in the public graph.
- [ ] Trial and warmup planner inputs are frozen during Run assembly and are not resolved from raw Benchmark Definition values during execution.
- [ ] Independent and Session Workloads preserve their existing arrival, admission, context, think-time, ready-selection, error, retry, exhaustion, and warmup semantics.
- [ ] Workload conformance tests prove isolated private Component instances, deterministic normalized output, unit-kind compatibility, and failure before target I/O for invalid combinations.
