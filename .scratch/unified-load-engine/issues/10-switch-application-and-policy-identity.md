# 10 — Switch application, warmup, and policy identity to the Trial seam

**What to build:** Make canonical CLI/library Trial execution and warmup compose frozen Trial inputs,
run every workload mode through `LoadEngine.run_trial(...)`, and persist the exact resolved scheduling
identity and contract version used for each Trial.

**Blocked by:** 06 — Migrate historical replay to the unified Trial loop; 09 — Migrate Session request rate to the unified Trial loop.

Status: resolved

- [x] Canonical application execution routes all five workload modes through `run_trial(...)` without type-based `decide`/`drive` routing.
- [x] Warmup uses the same Trial seam while receiving a policy instance distinct from every measured Trial.
- [x] `LoadEngine` receives no raw workload Pydantic model and performs no registry lookup or plugin replacement during execution.
- [x] Each Trial manifest records ordered scheduling binding category, name, version, normalized configuration, and critical identity data.
- [x] The canonical representation produces a stable `scheduling_policy_hash` that excludes factory addresses and mutable runtime state.
- [x] Manifest records `scheduling_contract_version="2"`, and policy-only changes do not alter that contract version.
- [x] CLI, TOML overrides, sweep Trials, first-Turn warmup, and library entry points preserve established observable behaviour.
- [x] Application integration tests prove Trial/warmup policy isolation and that every canonical caller uses the new seam.
- [x] Existing result schema and metric formulas remain unchanged; any newly discovered need to change them stops this ticket for user confirmation.

## Answer

Implemented through the single Trial-oriented `LoadEngine`, frozen scheduling policy, typed
commands, bounded runtime state, and canonical event/fact lifecycle. The five workload modes have
focused scheduling and engine coverage; no parallel production scheduler remains.
