# Unified LoadEngine acceptance audit

本审计对应 `.scratch/unified-load-engine/issues/12-verify-unified-scheduling-contract.md`，以
`LoadEngine.run_trial(...)`、application 运行入口、严格配置加载和 SQLite 事实读取作为公开验收
seam。验收要求领域事实语义等价与新的确定性顺序，不要求逐事件复刻 retired scheduler trace。

## 五模式 happy path 与 collision matrix

| workload | happy path | deterministic collision |
|---|---|---|
| fixed concurrency | `test_fixed_concurrency_runs_through_trial_seam_with_ordered_facts` | 同一测试让前两个 Attempt 反序完成，并证明 engine 仍按 dispatch sequence 发布 completion，同时有 buffered input 可用 |
| request rate | `test_request_rate_uses_one_global_absolute_permit_stream` | `test_request_rate_completion_precedes_same_tick_permit` |
| historical replay | `test_historical_replay_scales_one_absolute_schedule_from_first_record` | `test_historical_replay_completion_precedes_same_tick_due_request` |
| fixed active Sessions | `test_fixed_active_sessions_run_serial_turns_with_bounded_replacement` | `test_fixed_active_sessions_complete_before_same_tick_timer_and_input`，并由 `test_fixed_active_sessions_activate_same_due_timers_in_stable_order` 固定 timer 次序 |
| Session request rate | `test_session_request_rate_uses_one_global_trial_permit_stream` | `test_session_request_rate_orders_completion_timer_new_session_and_permit` |

上述 engine contract scenarios 位于 `tests/test_unified_load_engine.py`。Application 对五种 canonical
配置的端到端路由由以下测试覆盖：

- `test_application_runs_end_to_end_without_legacy_code`
- `test_application_routes_open_loop_modes_through_same_engine`
- `test_application_routes_fixed_active_sessions_with_conversation_builder`
- `test_application_routes_session_request_rate_with_explicit_admission`
- `test_all_workload_modes_persist_the_logical_request_contract` 以同一组固定语义基线验证五种模式的
  Logical Request/Attempt ID 关联、counts、Session facts、E2E metric point、Trial status 与 scheduling
  manifest 均从 SQLite 重新读取后保持一致。
- `test_trial_seam_contract_persists_summary_events_and_attempts` 只调用 `LoadEngine.run_trial(...)`，为
  五种模式注入 deterministic clock/cursor/client，并在同一场景断言 returned summary、emitted events、
  external Attempt records 和重新读取的 SQLite Logical Request/Attempt/Session/metric facts。

## 领域事实与生命周期矩阵

| 契约 | 证据 |
|---|---|
| Admit/Defer/Reject/Expired 保持不同终态 | `test_fixed_concurrency_rejection_terminates_without_an_attempt`、`test_fixed_concurrency_defer_reuses_logical_request_identity`、`test_fixed_concurrency_deferred_request_expires_at_duration_boundary` |
| Retry 复用 Logical Request ID 并生成新 Attempt ID | `test_session_request_rate_retry_preserves_logical_request_identity`、`test_retry_is_one_logical_request_with_distinct_attempt_facts` |
| Logical Request totals 与 Attempt facts 分离 | `test_retry_is_one_logical_request_with_distinct_attempt_facts`、`test_rejected_and_expired_requests_are_terminal_without_attempts` |
| duration 后不创建新 Attempt，boundary-before work 可 drain | `test_duration_boundary_successfully_drains_existing_attempt`、`test_duration_boundary_prevents_session_retry_attempt`、`test_session_boundary_successfully_drains_last_in_flight_attempt` |
| drain timeout 与 cancellation 产生唯一终态并清理 | `test_duration_drain_timeout_cancels_only_in_flight_attempts`、`test_session_drain_timeout_cancels_attempt_and_terminalizes_session`、`test_external_cancellation_emits_one_terminal_fact_per_in_flight_request`、`test_external_session_trial_cancellation_has_one_request_and_session_terminal`；`test_trial_seam_persists_deterministic_session_drain_timeout` 使用 manual clock 从 SQLite 验证 Session、Logical Request 与 Attempt drain 事实 |
| 异常 cleanup 不丢已完成 Attempt 事实 | `test_exception_cleanup_preserves_other_completed_independent_fact` 证明一个 terminal sink 失败时，已完成但尚未被主循环消费的另一 Independent Attempt 仍通过 typed cleanup fact 发布且不暴露 task |
| warmup 不污染 measured Trial policy/context | `test_application_warmup_uses_trial_prefix_but_excludes_results`、`test_session_first_turn_warmup_is_two_phase_and_seeds_steady_context` |
| 数据耗尽与有限 cycle 可终止 | `test_request_rate_stops_after_source_exhaustion_without_duration`、`test_cycling_cursor_stops_at_finite_duration_without_policy_stop` |
| persisted status、Attempt、Session 与 metric facts 完整 | `test_application_persists_drain_timeout_and_cancelled_attempt`、`test_store_persists_session_lifecycle_and_summary`、`test_finalize_persists_metric_points_but_not_summary_projection` |
| client hot-path 不回退到迁移前预算之外 | `test_client_overhead_stays_within_legacy_baseline_budget` |

## Policy identity 与可复现性

- `test_policy_identity_excludes_factories_but_includes_normalized_config` 验证 name、version、规范化
  config 与 binding order 构成稳定 hash，factory/runtime identity 不参与。
- `test_request_rate_seed_reproduces_due_and_dispatch_sequences` 与
  `test_weighted_session_request_rate_is_reproducible_from_seed` 验证 seeded command/dispatch 序列。
- `test_trial_policies_have_stable_identity_and_isolated_state`、
  `test_session_warmup_and_measured_trial_have_isolated_policy_instances` 验证每个 warmup/Trial 使用独立
  stateful policy instance。
- `test_application_runs_end_to_end_without_legacy_code`、
  `test_application_runs_sweep_from_one_prepared_selection` 和 warmup tests 从 persisted run manifest
  验证 `scheduling_contract_version="2"`、`scheduling_policy_hash`、ordered plugin identity 和 per-Trial
  scheduling executions。
- `test_seeded_policy_identity_and_trial_isolation_survive_manifest_persistence` 在同一结果库中证明相同
  seed 的隔离 Trial 持久化相同 policy hash，不同 seed 改变 hash，且 binding name/version/config/order
  完整保留。

## 有界内存、oversize 与 invariant cleanup

- `test_fixed_active_session_high_water_is_independent_of_workload_size` 与
  `test_session_timer_task_and_context_high_water_is_independent_of_workload_size` 以 3→30 Sessions 的
  increasing workload 证明 buffered units/MB、active Session references、think-time timer lifecycle、
  Attempt task high-water 与 dynamic context 始终受同一 count/MB ceiling 约束；Attempt/Session 总数增长
  而 `max_attempt_tasks`、`max_timer_references`、`max_session_references` 不突破冻结上限，正常完成后的
  三个 `remaining_*` 引用计数均为零。timer 统计包含 deferred/think-time heap、scheduled
  candidate arrival 与 next/active Permit；Session reference 额外包含 Permit 已选中的 Turn
  candidate，不再由 active Session count 间接推断清理完成。
- `test_deferred_state_bound_is_independent_of_workload_size` 以 3→300 independent units 分别覆盖 unit
  与 byte 先触顶，证明 pending/deferred state 与 input buffer 的共同上限不随输入总量增长；
  `test_deferred_and_buffered_requests_share_the_frozen_unit_bound` 和
  `test_deferred_and_buffered_requests_share_the_frozen_byte_bound` 保留单场景边界细节。
- `test_fixed_active_sessions_honor_recorded_think_time_and_context_high_water`、
  `test_dynamic_context_overflow_is_not_retained_or_dispatched` 和
  `test_warmed_context_overflow_terminalizes_started_session_without_dispatch` 覆盖 timer/context bound 与
  oversize cleanup。
- `test_fixed_active_sessions_reject_oversize_unit_with_mb_diagnostics` 和
  `test_cursor_unit_limit_violation_fails_before_admission` 证明 prepared unit 不存在首条例外。
- `test_unknown_policy_command_publishes_body_free_invariant_failure`、
  `test_unknown_completion_command_publishes_typed_invariant`、generation/eligibility/cause tests 证明
  invariant failure typed、body-free，并进入统一 cleanup。

## 架构与发布门禁

`tests/test_import_boundaries.py` 验证 `LoadEngine` 只有 `run_trial` 一个公开 async execution method，
不存在 controller-owned async loop、Session-specific runner 或 retired scheduling import。配置、schema
和 MB contract 由 `tests/test_config_and_application.py` 与 `tests/test_config_schema_export.py` 覆盖。
Application diagnostics 还持久化 Attempt task、timer 和 Session reference 的 high-water/remaining
计数，使 release gate 不依赖读取 engine 私有 collection。

### Production code 净值审计

- Production Python AST 规范化逻辑行：`10471 -> 10499`；[ADR-0002](../docs/adr/0002-unify-trial-scheduling-in-load-engine.md)
  已正式以可执行门禁取代早期蓝图 19.2 的数值估算。总门限 `<=10500`，core + engine +
  application 为 `3781 <= 3800`，`load_engine.py` 为 `1145 <= 1160`。蓝图 19.5 的净值审计
  与禁止重复主线要求仍然有效。
- Ticket 12 验收时新增的 `engine/runtime_state.py` 仅抽取 Trial runtime counters 与可观测 reference
  accounting；该句记录的是当时的审计基线。完成 runtime ownership 收口后，Independent 与
  Session typed variant 拥有 collections、lifecycle/Turn transition、bounds、reference accounting、幂等
  cleanup 和 immutable final snapshot。`LoadEngine` 不再取得 Attempt task collection，也不再分别编排
  Independent/Session cleanup；它保留 clock、tick order、policy、events、boundary、drain 与 cancellation
  ownership。最终 production/core/load-engine AST 为 `10496/3778/715`，三项可执行 gate 全部通过。
- Ticket 12 是统一主线的验收阶段，未引入第二调度路径或 compatibility facade；没有待后续
  删除的 legacy production path。净增 28 行用于直接证明 task/timer/Session reference 的有界与释放。

最终非 E2E 门禁：

```bash
uv lock --check
uv run ruff check perf_benchmark tests
uv run python -m compileall -q perf_benchmark
uv run pytest -q --ignore=tests/e2e
git diff --check
```

Docker、网络、真实模型和 MySQL 验收不在默认门禁内，未获得明确授权时不运行。
