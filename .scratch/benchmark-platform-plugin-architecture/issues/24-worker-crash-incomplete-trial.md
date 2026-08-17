# 24 — 固化 worker 崩溃与 incomplete Trial 语义

**What to build:** worker、机器或 Runtime 崩溃时保留事实并使当前 Trial 无效，绝不从中断点续跑同一 Trial。

**Blocked by:** 12 — 恢复观察仍存活的 worker; 22 — 增加有界 WAL 和幂等 Fact ingestion; 23 — 让 Online Projection 与 replay Projection 收敛

**Status:** resolved

- [x] 当前 Trial 标记 `incomplete_worker_crash`/`incomplete_target_failure`/`incomplete_configuration` 并保留已持久化 Facts。
- [x] worker 崩溃只封存当前 Trial，后续只能创建新的 Trial identity，不会拼接 Attempt。
- [x] incomplete Trial 不进入正式 Projection；仅允许显式 diagnostic projection，且不改变源状态。
- [x] Run interruption seals all running Trials and prevents completion/final projection.
- [x] Web Run control exposes `tool_crashed`, `target_failed`, and `configuration_failed`; worker exposes non-zero exit as `failure_kind=tool_crash`.

Evidence: `uv run pytest -q tests/test_worker_supervisor.py tests/test_run_control.py tests/test_fact_ingestion.py tests/test_result_projection_artifacts.py` (40 passed); `uv run pytest -q tests/test_results_store.py -k 'not queue_high_water and not creates_complete_canonical_schema'` (26 passed).
