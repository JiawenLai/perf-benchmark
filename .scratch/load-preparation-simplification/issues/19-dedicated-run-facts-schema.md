# 19 — Replace Generic Manifests with Dedicated Run Facts

**What to build:** Persist the exact configuration, artifact, Allocation, scheduling, diagnostic, and execution facts needed to explain and reproject a Run without a generic manifest or resume contract.

**Blocked by:** 09 — Freeze the Runtime Component Graph Handoff; 15 — Freeze Fixed Trial Allocation Before Materialization; 16 — Freeze the Adaptive Allocation Envelope.

**Status:** resolved

- [x] The result schema stores sanitized effective configuration separately from Prepared Dataset, Selection, Prepared Workload, selected-ID, and Allocation identities.
- [x] Trial facts store warmup/measured Allocation ranges, scheduling policy facts, and scheduling contract version through dedicated typed fields or tables.
- [x] Preparation Execution retains payload-free status, stage, errors, artifacts, and secondary cleanup diagnostics independently of Run status.
- [x] Logical Request, Attempt, Session, Trial, diagnostics, and Result Projection facts remain complete and recomputable.
- [x] Generic Run and Dataset manifest models and the generic run-manifest schema column are removed.
- [x] Fixed modules are not represented as fake Plugin bindings; Selection uses a fixed policy identity rather than `PluginBinding`.
- [x] Existing incompatible result databases fail schema validation without migration, compatibility views, or fallback.
- [x] Persistence tests cover complete, interrupted, adaptive, cleanup-failed, and post-process-failed Runs.

## Answer

Result persistence now uses schema v6 with typed `RunFacts`, `TrialFacts`, `SchedulingFacts`, dedicated `run_artifacts`, typed Trial allocation fields, and `scheduling_facts`. The generic `runs.manifest_json` and generic `DatasetManifest` model are gone. Selection persists `selection_policy_identity` and typed artifact identities instead of a fake Plugin binding. Preparation Execution remains in its independent payload-free journal, while Run status and post-process failures are stored separately. The canonical schema signature rejects old result databases without migration or compatibility views.

## Verification

- `uv run pytest -q tests/test_dedicated_run_facts.py tests/test_preparation_executions.py tests/test_fixed_allocation_preparation.py tests/test_adaptive_slo.py tests/test_fact_ingestion.py tests/test_results_store.py tests/test_trial_phase_execution.py tests/test_trial_projection.py tests/test_repetitions.py tests/test_trial_scheduling_composition.py tests/test_unified_load_engine.py` (252 passed)
- `uv run pytest -q --ignore=tests/e2e` attempted (1078 passed, 1 skipped, 31 failed); remaining failures are stale report/export/sync/legacy readers reserved for Tickets 20/21 and unrelated dirty-worktree changes.
- `uv run python -m compileall -q perf_benchmark` passed.
- `uv run ruff check` on all Ticket 19 implementation and persistence test paths passed.
- Full `uv run ruff check` is blocked by three unrelated unused imports in the dirty `tests/test_health_diagnostics.py`.
- `git diff --check` is clean for Ticket 19 hunks; the worktree-wide check still reports an unrelated pre-existing blank line in `tests/test_health_diagnostics.py`.
