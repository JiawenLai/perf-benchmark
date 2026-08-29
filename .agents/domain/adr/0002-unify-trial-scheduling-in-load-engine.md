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
[`bluemap/unified_load_engine_architecture.md`](../../../bluemap/unified_load_engine_architecture.md).

## Code-size decision

The initial whole-repository targets in `bluemap/implementation_blueprint.md` section 19.2 were
planning estimates written before the canonical dataset, result, configuration, and unified Trial
paths were complete. The executable gates are defined only in `tests/test_code_size_gates.py`.
The accepted gates set production Python to `<= 12950` AST-normalized lines, non-command production
to `<= 11950`, CLI command adapters to `<= 1005`, core + engine + application to `<= 5050`,
datasets to `<= 2900`, protocols to `<= 900`, results to `<= 1850`, and config plus canonical CLI to
`<= 970`. The default per-file ceiling is `460`; explicit ceilings are
`config/models.py <= 660`, `engine/kernel/trial.py <= 539`, and
`engine/kernel/load_engine.py <= 1160`.

The blueprint's qualitative constraints and section 19.5 net-value audit remain in force: these
ceilings may not grow merely to accommodate a change, duplicated scheduling paths are forbidden,
and each change must still account for added abstractions and legacy code deletion.

The current measured implementation is `12898` production lines and `4944` core + engine +
application lines. Package sub-gates remain deliberately tight (`2900/2900` datasets,
`900/900` protocols, and `1849/1850` results), so new work must remove duplication or justify a
corresponding executable-gate decision. This decision does not accept or resolve the separate result
schema compatibility decision. See
[current architecture status](../../docs/concepts/architecture-status.md).

### Architecture Deepening v2 gate decision

The accepted ceilings above continue to apply to established modules. Architecture Deepening v2
adds the binding reconstruction helper, private Attempt lifecycle, canonical results evidence
reader, and their migrated adapters; these owned modules are measured as one explicit bounded
surface with a `<= 750` AST-normalized-line gate. The established production, non-command, core,
and results totals remain checked against the ceilings above after excluding only those named
modules. This records a scoped architecture decision for new facts and lifecycle ownership; it is
not a general production-budget increase and does not permit unrelated growth.
