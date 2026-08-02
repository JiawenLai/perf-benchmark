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
paths were complete. The executable gates are defined only in `tests/test_code_size_gates.py`.
The accepted gates set production Python to `<= 11530` AST-normalized lines,
core + engine + application to `<= 4590`, datasets to `<= 2600`, protocols to `<= 700`, results to
`<= 1600`, and a default per-file ceiling of `460`. Explicit ceilings are
`config/models.py <= 590`, `engine/trial.py <= 539`, and `engine/load_engine.py <= 1160`.

The blueprint's qualitative constraints and section 19.5 net-value audit remain in force: these
ceilings may not grow merely to accommodate a change, duplicated scheduling paths are forbidden,
and each change must still account for added abstractions and legacy code deletion.

The previous `11400/4500` gates measured `11393/4497` before the frozen scheduling resolution,
prepared Trial run lifecycle, runtime reference accounting, and fact-driven atomic projection were
complete, leaving only `7/3` lines of headroom. Restoring those limits would require deleting
externally verified responsibilities rather than duplicate paths. The completed net-value audit
removed a shallow Trial state adapter and the untyped scheduling payload from `ComponentGraph`; the
result measures `11521/4579`. The revised gates leave only `9/11` lines of headroom and therefore
record the accepted implementation rather than funding another layer. This decision does not accept
or resolve the separate result schema v4 compatibility decision. See
[current architecture status](../concepts/architecture-status.md).
