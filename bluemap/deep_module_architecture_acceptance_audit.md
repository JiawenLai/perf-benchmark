# Deep module architecture acceptance audit

本审计对应 `.scratch/deep-module-architecture/issues/14-verify-deep-module-architecture.md`。
验收固定点为统一 LoadEngine 主线完成后的架构，公开测试 seam 是
`LoadEngine.run_trial(...)`、`resolve_trial_input(...)`、`WorkloadFeed`、聚焦 SQLite
fact/projection/Post-process 模块，以及 `TrialPhaseExecutor.execute(...)`。内部重构不改变 CLI、TOML、
prepared Selection、SQLite schema、指标公式、报告、export、remote sync 或五种 workload 语义。

## 五种 workload 与 Trial 生命周期

| workload | happy path | deterministic same-tick |
|---|---|---|
| fixed concurrency | `test_fixed_concurrency_runs_through_trial_seam_with_ordered_facts` | `test_fixed_concurrency_orders_same_tick_completions_deterministically` |
| request rate | `test_request_rate_uses_one_global_absolute_permit_stream` | `test_request_rate_completion_precedes_same_tick_permit` |
| historical replay | `test_historical_replay_scales_one_absolute_schedule_from_first_record` | `test_historical_replay_completion_precedes_same_tick_due_request` |
| fixed active Sessions | `test_fixed_active_sessions_run_serial_turns_with_bounded_replacement` | `test_fixed_active_sessions_complete_before_same_tick_timer_and_input` |
| Session request rate | `test_session_request_rate_uses_one_global_trial_permit_stream` | `test_session_request_rate_orders_completion_timer_new_session_and_permit` |

`test_trial_seam_contract_persists_summary_events_and_attempts` 和
`test_all_workload_modes_persist_the_logical_request_contract` 以同一 public Trial/SQLite seam 验证五种模式。
retry、duration、drain timeout、cancellation、exhaustion、warmup 与 terminal cleanup 分别由
`tests/test_unified_load_engine.py`、`tests/test_config_and_application.py` 和
`tests/test_trial_phase_execution.py` 的对应 lifecycle 场景覆盖。
`test_application_enters_one_phase_execution_seam_per_trial` 通过完整 application Trial、唯一持久化 Trial
和唯一 scheduling trace 验证每个计划只产生一次 phase execution。

## Scheduling identity 与可复现性

- `test_all_workload_modes_resolve_to_one_frozen_trial_input` 覆盖五个 typed mode adapter。
- `test_independent_modes_resolve_exact_limits_and_manifest`、
  `test_session_modes_preserve_limits_identity_and_binding_order` 固定 limits、binding order、normalized
  config、manifest inputs 与 contract version。
- `test_seeded_policy_identity_and_trial_isolation_survive_manifest_persistence` 验证 policy hash、seed
  reproducibility、完整 manifest persistence 与 Trial isolation。
- `test_session_warmup_and_measured_trial_have_isolated_policy_instances` 和 Ticket 13 phase tests 验证
  request/first-turn warmup 与 measured policy、facts、context handoff 隔离。

## Prepared Selection 与有界 feed

`tests/test_prepared_workload_feed.py` 通过 SQLite 与 in-memory 两个 adapter 验证 frozen rank window、
cycle、Session Turn 顺序、exhaustion、immutable diagnostics、idempotent cleanup、只读 selection/prepared
SQLite 和 worker-thread isolation。`test_sqlite_feed_high_water_depends_on_plan_not_prepared_size` 证明
increasing prepared data 下 count/MB high-water 只由 frozen `FeedPlan` 决定；application 和 engine 不持有
raw cursor，runtime 只消费 async fetch seam。

## SQLite facts、projection、reports 与 Post-process

- `tests/test_results_store.py` 固定 canonical schema、Logical Request/Attempt/Session/Permit facts、writer
  backpressure、formula version、summary、quality 与 metric points。
- `tests/test_trial_projection.py` 验证 persisted facts 到 summary/quality/metric points/diagnostics/completed
  transition 的单事务 projection、精确 workload-window 边界、rollback 和 O(1) Python 辅助内存。
- `tests/test_report_exports.py` 验证 bounded report queries、HTML/CSV/XLSX/export 与 comparison projection。
- `tests/test_post_process_executions.py`、`tests/test_post_run_sync.py` 和 `tests/test_sync_cli.py` 验证
  append-only Post-process Execution、outbox、retry/failure、remote projection、redaction 与 focused sync seam。
- `test_phase_sqlite_work_runs_outside_the_event_loop_thread` 和
  `test_application_enters_one_phase_execution_seam_per_trial` 验证 Trial/Run projection 等阻塞 SQLite
  工作位于明确线程 seam；`test_failure_facts_redact_configured_secrets_and_sensitive_content` 与 cleanup
  diagnostics 回归验证配置 secret、prompt/response 类错误信息不会进入持久化事实。
  Trial/Run projection 进行中 cancellation tests 进一步证明 thread 完成后才应用失败状态，避免
  `completed`/`failed` SQLite 竞态。

SQLite schema、`FORMULA_VERSION`、metric definitions、quality criteria、report/export columns 和 remote-sync
projection 均继续从 canonical facts 读取，没有兼容 facade 或第二套投影路径。

## 内存与 cleanup 证据

- Trial state：`test_fixed_active_session_high_water_is_independent_of_workload_size`、
  `test_deferred_state_bound_is_independent_of_workload_size`、
  `test_session_timer_task_and_context_high_water_is_independent_of_workload_size`。
- Runtime feed：`test_sqlite_feed_high_water_depends_on_plan_not_prepared_size`。
- Writer queue：`test_store_queue_high_water_is_independent_of_workload_size` 以 20/2000 facts staircase
  验证 queue high-water 始终受配置容量约束且不丢事实。
- Workload-window projection：`test_projection_python_memory_is_bounded_by_successful_fact_count`。
- Phase cleanup/failure precedence：Ticket 13 integration tests覆盖 engine、publisher、persistence、feed、
  first-turn、cancellation 与 late cleanup 组合，并证明 persistence > earliest execution > cleanup diagnostic。

以上 tests 只断言 public result、facts、immutable snapshots、diagnostics 与 resource effects，不读取 Trial
runtime 私有 collection。

## 架构净值与 retired seam

`test_deep_module_architecture_exposes_only_canonical_seams` 与既有 import/code-size gates 共同证明：

- 无永久 `PolicyParts`、raw cursor、synchronous runtime feed、`SqliteResultStore`、legacy warmup orchestration
  或重复 Trial phase seam；
- canonical public execution interfaces 是 `LoadEngine.run_trial(...)` 与
  `TrialPhaseExecutor.execute(...)`；
- production `WorkloadFeed` 同时拥有 async fetch、diagnostics、exhaustion 与 close lifecycle，且不暴露
  synchronous fetch fallback；
- 包括嵌套测试目录与 fixtures 在内的 tests 不依赖 runtime private collections；
- “Trial Runtime” 未进入 `CONTEXT.md` ubiquitous language；
- AST-normalized production code size `10498 <= 10500`，core + engine + application
  `3770 <= 3800`，results
  `1554 <= 1600`，不高于可执行 baseline/gates。

Ticket 03 新增 exact fixed-workload preparation 与 bounded diagnostics 后，可执行基线从
production/core+engine+application/datasets/protocols/config+CLI
`11971/4761/2786/698/894` 临时变为 `12319/4864/2842/867/914`。diagnostics transport 和
Prometheus wire parser 按 D2 归属 protocols，而 application 只保留强类型 Slot 编排。门禁无余量
固定在该值；净增长 `348` 个 AST-normalized production lines 由 issue 10 的删除门禁承接，
必须在不删除 ticket 03 行为测试的前提下恢复原基线。

## 最终默认门禁

```bash
uv lock --check
uv run ruff check perf_benchmark tests
uv run python -m compileall -q perf_benchmark
uv run pytest -q --ignore=tests/e2e
git diff --check
```

Docker、网络、真实模型、MySQL 和显式大数据门禁不在默认授权内，本审计未运行这些场景。
