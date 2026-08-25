# 01 — Establish the public Workload Plugin and PluginGraph contract

**What to build:** Make Run composition expose one complete Workload Plugin through a frozen
PluginGraph. A compiled Benchmark Definition must produce exactly one `workload` Contract Binding,
with normalized identity, version, criticality, configuration, and provenance. The graph must not
expose private scheduling Policies, trial planners, or warmup planners as public Slots.

**Blocked by:** None — can start immediately.

**Status:** resolved

- [x] Definition compilation requires exactly one Workload provider and rejects missing or duplicate providers before Dataset I/O.
- [x] The frozen graph exposes the complete Workload binding and retains existing public Protocol, observation, reporting, and result Contract cardinalities.
- [x] Graph manifests and Run Snapshots contain the Workload Plugin identity and normalized configuration, but no retired scheduling Policy Slot.
- [x] Retired workload-controller, arrival-policy, admission-policy, ready-selection-policy, think-time-policy, context-policy, error-policy, trial-planner, and warmup-planner Slots are absent and have no compatibility alias.
- [x] Graph freezing prevents later catalog or configuration mutation from changing the active Run.
- [x] Public composition tests cover arbitrary Activation names, strict configuration, provider cardinality, deterministic manifest identity, and rejection before external I/O.

## Answer

Public PluginGraph assembly now emits exactly one frozen `workload` binding (cardinality 1..1) and retains the public protocol/observation/reporting/result Slots. Retired scheduling Policy Slots are absent from the public graph; private Component identities live only inside the frozen Workload plan. `test_component_freeze`, `test_run_assembly_contract`, and `test_workload_plugins` cover provider cardinality, deterministic manifest identity, and pre-I/O rejection.
