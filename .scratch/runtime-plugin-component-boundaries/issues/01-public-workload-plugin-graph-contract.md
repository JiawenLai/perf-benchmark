# 01 — Establish the public Workload Plugin and PluginGraph contract

**What to build:** Make Run composition expose one complete Workload Plugin through a frozen
PluginGraph. A compiled Benchmark Definition must produce exactly one `workload` Contract Binding,
with normalized identity, version, criticality, configuration, and provenance. The graph must not
expose private scheduling Policies, trial planners, or warmup planners as public Slots.

**Blocked by:** None — can start immediately.

**Status:** ready-for-agent

- [ ] Definition compilation requires exactly one Workload provider and rejects missing or duplicate providers before Dataset I/O.
- [ ] The frozen graph exposes the complete Workload binding and retains existing public Protocol, observation, reporting, and result Contract cardinalities.
- [ ] Graph manifests and Run Snapshots contain the Workload Plugin identity and normalized configuration, but no retired scheduling Policy Slot.
- [ ] Retired workload-controller, arrival-policy, admission-policy, ready-selection-policy, think-time-policy, context-policy, error-policy, trial-planner, and warmup-planner Slots are absent and have no compatibility alias.
- [ ] Graph freezing prevents later catalog or configuration mutation from changing the active Run.
- [ ] Public composition tests cover arbitrary Activation names, strict configuration, provider cardinality, deterministic manifest identity, and rejection before external I/O.
