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

## Code-size decision

The initial whole-repository targets in `bluemap/implementation_blueprint.md` section 19.2 were
planning estimates written before the canonical dataset, result, configuration, and unified Trial
paths were complete. This accepted ADR supersedes only those numeric estimates with the executable
release gates in `tests/test_code_size_gates.py`: production Python `<= 10500` AST-normalized lines,
core + engine + application `<= 3800`, and a default per-file ceiling of `460`. The deep canonical
modules have explicit ceilings of `config/models.py <= 495`, `engine/trial.py <= 539`, and
`engine/load_engine.py <= 1160`.

The blueprint's qualitative constraints and section 19.5 net-value audit remain in force: these
ceilings may not grow to accommodate a change, duplicated scheduling paths are forbidden, and each
change must still account for added abstractions and legacy code deletion.
