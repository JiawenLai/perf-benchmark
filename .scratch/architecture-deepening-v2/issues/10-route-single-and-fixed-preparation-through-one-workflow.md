# 10 - Route Single and Fixed Trial Preparation Through One Workflow

**What to build:** Make single Trial and fixed Sweep preparation run from workload demand through
Selection creation and Allocation finalization in one frozen `Trial Preparation` workflow.

**Blocked by:** 04 - Remove Parallel Plugin Configuration Authority; 09 - Unify Trial Preparation Demand Arithmetic.

Status: resolved

- [x] Single and fixed Sweep produce the same complete Selection/Allocation fact shape.
- [x] Trial descriptions, warmup plans, Selection, and allocation identity are finalized in one owned order.
- [x] Selection is never published when exact demand is unavailable or insufficient.
- [x] Warmup/measured exclusion and reuse/disjoint behavior remain unchanged.
- [x] Application Run tests verify no target I/O occurs before preparation succeeds.

## Answer

`prepare_trial_run` owns the single/fixed workflow from graph-bound planning through disk-backed
Selection and canonical frozen Allocation, before target preflight or protocol execution.
