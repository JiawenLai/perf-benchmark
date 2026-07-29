# Unify Trial scheduling in LoadEngine

Status: accepted

All five workload modes will execute through one Trial-oriented `LoadEngine.run_trial(...)`
interface and one bounded async loop; application composition resolves a Trial-scoped scheduling
policy, while `LoadEngine` owns time, runtime state, lifecycle validation, IDs, event ordering,
drain, and cancellation. This rejects the existing `decide`/`drive` split and a parallel
`WorkloadScheduler` module, while preserving the domain distinction that an independent request is
not a one-Turn Session. The choice concentrates deterministic scheduling and bounded-memory
enforcement behind one deep interface; migration uses expand-contract, and acceptance preserves
domain-fact semantics under a new versioned event-order contract rather than reproducing old traces
event for event. The detailed contract is recorded in
[`bluemap/unified_load_engine_architecture.md`](../../bluemap/unified_load_engine_architecture.md).
