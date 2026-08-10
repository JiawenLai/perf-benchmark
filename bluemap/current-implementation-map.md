# Current implementation map

> 当前实现基线：2026-08-04。本文档优先于早期蓝图、切片计划和阶段性审计中的旧数字。不变的架构约束仍以
> `implementation_blueprint.md` 、`unified_load_engine_architecture.md` 和 ADR 为准；如果两者冲突，先记录决策再修改代码。

## 一项概览

```text
CLI / EffectiveConfig
  -> frozen preparation ComponentGraph
  -> WorkloadPreparer.prepare()
  -> Prepared Dataset + frozen Selection + exact Trial Allocation
  -> model preflight + final frozen ComponentGraph + SchedulingResolution
  -> TrialPhaseExecutor.execute()
  -> WorkloadFeed -> LoadEngine.run_trial()
  -> ProtocolClient -> EventEnvelope
  -> PersistedFactIngestion -> TrialProjection -> RunProjection
  -> Reporter / Exporter / Result Sink (PostProcessExecution)
```

完整的流程图、架构图、运行时序图、数据流图和四组状态转换图见
[architecture-diagrams.md](architecture-diagrams.md)。

## Canonical module seams

| 责任 | 当前接口 | 主要实现 |
|---|---|---|
| 严格配置 | `load_effective_config(...)` | `perf_benchmark/config` |
| 组件冻结 | `build_component_graph(...)` | `application/components.py` |
| 数据准备 | `WorkloadPreparer.prepare(...)` | `application/workload_preparer.py` + `datasets/preparation` |
| 运行供给 | `WorkloadFeed.fetch_*_async(...)` | `application/workload_feed.py` |
| Trial 计划 | `prepare_trial_run(...)` | `application/trial_assembly.py` |
| 调度解析 | `resolve_scheduling_resolution(...)` / `resolve_trial_input(...)` | `application/scheduling.py` |
| Trial 阶段 | `TrialPhaseExecutor.execute(...)` | `application/phase_execution.py` |
| 统一调度 | `LoadEngine.run_trial(...)` | `engine/load_engine.py` |
| 协议执行 | `ProtocolClient.execute(...)` | `protocols` |
| 事实写入 | `PersistedFactIngestion` | `results/ingestion.py` |
| Trial 投影 | `TrialProjection.project(...)` | `results/projection.py` |
| Run 投影 | `complete_run_projection(...)` | `results/run_projection.py` |
| 后处理 | `PostProcessExecutions` | `results/post_process.py` |

## 不可违反的约束

- `core` 不依赖 CLI、SQLite、HTTP 或具体报告。
- `application` 是唯一 composition root；Plugin 在 Run 前解析并冻结。
- prepared snapshot、Selection、Trial Allocation 在 runtime 前冻结；runtime 只通过有界 `WorkloadFeed` 读取。
- 五种 workload 共用一个 `LoadEngine.run_trial(...)` async loop，不恢复模式专属 runner。
- completion 优先于 timer、Permit 和 input；policy 只返回 typed command，不直接改写 runtime state。
- SQLite 保存原始事实和 versioned metric points；报告、容量判定和远端投影从事实重新计算。
- 数据、feed、SQLite 批量写入与投影的阻塞工作不得阻塞 event loop，大数据内存上界由 count/MB 与并发限制决定。

## 结果事实

当前 canonical result schema 为 v5 (`perf-benchmark-results-v5`)，核心事实表为：

```text
runs -> trials -> logical_requests -> request_results (Attempt)
                   |              -> session_results
                   |              -> arrival_facts
                   -> metric_points / diagnostics
runs -> result_outbox -> post_process_executions
```

Trial projection 在同一 transaction 中保存 diagnostics、measured/steady bounds、metric points 并将 Trial 标记为
`completed`。Run projection 只在所有 Trial 完成后创建远端 outbox。Export/sync 每次使用独立
`PostProcessExecution`，失败与重试不覆盖原 Run 事实。

## 当前验收

2026-08-04 当前已执行：

```text
uv run pytest -q --ignore=tests/e2e
873 passed, 2 skipped
```

`tests/e2e/test_ollama_model_services.py` 为 22 个真实模型服务 E2E，另有 7 个生命周期策略 E2E，
全量为 29 个独立 E2E：

- OpenQA `open_qa.jsonl`：固定 sweep 与自适应 ACC；
- SWE-Bench `swe_bench_openai_new_matched_v6`：同用户 Turn 串行、跨 Session 并发；
- `openai-chat` 流式与新增的 `stream=false` 普通 Chat；
- embedding、rerank、multimodal、audio。
- HTML export、request warmup 隔离、request-rate、fixed-active-sessions、瞬时失败重试、
  length-pair selection；另有 seeded synthetic generation 与 adaptive SLO concurrency 场景。

本次显式外部门禁也通过：隔离 MySQL 8.4 `1 passed`；100k/1m/2m preparation RSS 为
`47.1875/47.25/47.234375 MiB`；Helm lint 为 `1 chart(s) linted, 0 chart(s) failed`。

## 待收口项

1. 仓库外插件 discovery 仍是条件性 P2；只有出现真实包外需求后才增加 allowlisted entry points。
2. 新功能继续遵守 code-size gates；Responses、双 Hub runtime dataset cache、occupancy/session
   projection 与 client-health diagnostics 已拆到各自 canonical seam。门禁基线随这些已确认能力
   更新，并继续分别约束 command adapters、core surface 和各 blueprint package，禁止后续功能借用
   未隔离的执行路径增长。

schema v5/公式演进策略已由 ADR-0003 收口；`TrialProjection` 只接受 typed request 并保留版本化
metric points；`results.reporting` 到 CLI 的反向 facade 已删除并由 import boundary 测试保护。

## 文档清理

已删除不再被代码、测试或当前蓝图引用的阶段性文件：

- `blueprint_conformance.md`
- `refactoring_first_slice_plan.md`
- `refactoring_completion_audit.md`
- `refactoring_result_equivalence_audit.md` 与 `.json`
- `legacy_cli_matrix.md`
- `legacy_dataset_matrix.md`

仍保留 `legacy_repository_artifacts.md`，因为 `tests/test_release_assets.py` 使用它作为发布资产迁移决策门禁。
