# 当前架构状态

> Agent 内部架构评估快照；公开架构以 `docs/architecture.md` 为准。

本文记录 2026-08-29 工作树的架构状态（相对 2026-08-10 快照修订了命名与 schema 指针）。它面向维护者，结论以当前代码、架构门禁、
全量测试和真实 Ollama E2E 为依据；代码是当前实现基线，
其他文件保存规范性决策和仍有价值的验收证据。

完整的流程、模块、时序、数据流和状态图见
[当前实现流程图](../architecture/README.md)。

## 总体结论

当前架构已经从“多个模式各自编排”收敛为一条可追溯主流程，核心模块的 seam 基本清晰：

```text
BenchmarkDefinition -> BenchmarkCompilation(chassis + PluginInstance)
  -> Corpus + frozen Selection -> frozen PluginGraph
  -> Trial plan + frozen scheduling resolution
  -> TrialPhaseExecutor.execute(...)
  -> WorkloadFeed -> LoadEngine.run_trial(...)
  -> PersistedFactIngestion
  -> TrialProjection / RunProjection
  -> Reporter / Exporter / Result Sink
```

定性评价是“结构健康、关键投影边界已收口”。统一 Trial 执行、有界 feed、事实摄取、原子投影和
Post-process Execution 都已经成为有真实职责的深模块；schema/公式演进、重投影接口和 results/CLI
依赖方向已有正式决策。主要剩余风险是各包代码量预算仍很紧。

## 已形成的深模块

| 模块 | 主要 interface | 深度与 locality |
|---|---|---|
| 数据准备 | `WorkloadPreparer.prepare(...)` / `DatasetPreparer.prepare(...)` | 固定 Route、Profile、canonical candidate sink、selected-only materialization 和有界 cache 集中在一条准备主链 |
| 运行数据供给 | `application.workload_feed.WorkloadFeed` 的 async fetch/diagnostics/close | rank window、cycle、count/MB 上限、只读 Prepared Workload 和线程隔离由 feed 统一拥有 |
| 调度解析 | `resolve_scheduling_resolution(...)`、`resolve_trial_input(...)` | 五种公开 Trial mode 的 mapping、binding order、identity、limits 和 policy construction 集中解析 |
| Trial 调度 | `LoadEngine.run_trial(...)` | 唯一 async loop 拥有 clock、command apply、Attempt、timer、drain、cancellation 和确定性事件顺序 |
| Trial 阶段 | `TrialPhaseExecutor.execute(...)` | request warmup、first-turn warmup、measured、feed/publisher/persistence/cleanup 共用同一生命周期 |
| 事实写入 | `PersistedFactIngestion` | Run/Trial lifecycle 和有界异步 event writer 集中，不负责展示投影 |
| Trial 投影 | `TrialProjection.project(...)` | 从持久化事实重算 summary、quality、metric points，并与 completed 状态原子提交 |
| 后处理 | `PostProcessExecutions` | export、remote sync、outbox retry 使用 append-only execution 事实，不改写原 Run |

删除任一上述模块都会使生命周期、上限、事务或顺序知识重新散回多个调用方，说明这些模块
已经在提供实际 leverage，而不是简单透传。

## 关键架构约束

- `core` 只依赖标准库和 `core` 自身；`engine` 不拥有 SQLite、HTTP 或 CLI adapter。
- 五种公开 Trial mode 只有一个 Trial 执行 interface，Run 中断后不允许恢复模式专属 async loop。
- prepared dataset 和 Selection 在 Trial 前冻结；runtime 只通过 async `WorkloadFeed` 读取。
- 同 tick completion、timer、Permit 和 input 的顺序由 engine 固定，policy 只能返回 typed command。
- SQLite 保存事实；报告、远端投影和质量判定从事实与 versioned metric points 读取。
- 阻塞的 SQLite、prepared feed 和投影工作必须位于明确线程 seam。
- Cross-process `RuntimeCommand`/`RuntimeEvent`（ADR 0086 + loopback 测试）是 Adapter 线协议；
  live load path 仍用 in-process `RuntimeAdapter` + `EventEnvelope` Host Events。

这些约束由 `tests/test_import_boundaries.py`、`tests/test_unified_load_engine.py`、
`tests/test_prepared_workload_feed.py`、`tests/test_config_and_application.py`、
`tests/test_fixed_sweep_assembly.py`、`tests/test_independent_single_run.py`、
`tests/test_fact_ingestion.py` 和 `tests/test_trial_projection.py` 等测试保护。

## 当前风险与已收口项

### 1. 代码量门禁已按 seam 深化

当前 AST-normalized 数量与工作树门禁如下：

| 范围 | 当前 | 门禁 | 余量 |
|---|---:|---:|---:|
| production 全包 | 见 `test_code_size_gates` | 12950 | 紧 |
| datasets 非 loading | ~541 | 2900 | 大量 |
| PLUGIN_SURFACE | ~1811 | 1820 | ~9（含 Catalog telemetry/analyzer） |
| results 通用桶 | ~1512 | 1520 | ~8 |
| results 包（除 trial_evidence） | ~3992 | 4000 | ~8 |

> 上表为 2026-08-26 修订；勿再引用过时的 datasets/results「余量 0 / 门禁 1850」数字。
> Cross-process Runtime Protocol loopback 与 Session `CANDIDATE_DUE` 已落地；Catalog `telemetry`/`analyzer` 为 typed 可选激活。

独立总门禁为 12950，分桶门禁同时约束新增能力。export 和 generation-profile
命令 adapter 已移入 `cli/commands`；model preflight 移到 application 准备阶段；无生产调用的
protocol 装饰器、middleware 转发函数和 subscriber 浅模块已删除。results/protocols 因此分别
回收 66/35 行余量，后续功能仍须遵守 replace-don't-layer。

### 2. schema v12 与重投影决策已关闭

当前唯一可写 schema 为 `perf-benchmark-results-v12`（见 ADR-0003）；历史 schema 不升级或迁移。
公式升级通过不同 `formula_version` 的 metric points 并存。正式运行时投影只从 completed Trial
的冻结 policy、measured boundaries 和事实生成指标点。

### 3. Trial projection interface 已统一

`TrialProjection.project(...)` 只接受 `TrialProjectionRequest`。goodput / slo / stop policy
只从 Trial 开始时冻结的 `projection_policy_json` 读取，测试禁止恢复字符串/`**kwargs` 入口。

### 4. results 到 CLI 的反向依赖已删除

`perf_benchmark.results.reporting` 只导出报告 renderer；架构测试扫描全部 results 模块并禁止任何
`perf_benchmark.cli` import。

## 本轮已关闭的性能回归

100 请求场景曾出现客户端 CPU 门禁间歇失败。修复通过减少 runtime hot path 的
重复引用观测与 completion 扫描解决该问题，未改动 `30 µs/request` 预算。最终在隔离
进程中连续执行 100 次原 CPU 门禁，100 次全部通过；完整非 E2E 套件也已通过。
`test_capacity_trial_stays_within_runtime_interface_call_budget` 另外把 `run_trial(...)` 在
`runtime_state.py` 和 `runtime_types.py` 中的调用总量限制为 3000，与原 CPU 门禁共同
防止 hot path 退化。该问题已关闭，但两项门禁应继续保留。

## 下一轮改进优先级

1. 新功能优先深化现有 module，不新增并行 orchestration、store facade 或 workload loop；
2. 若出现真实包外插件需求，再设计 allowlisted entry-point 装载和 provenance；
3. schema 不兼容时 fail-fast，不升级、迁移或猜测修补用户结果库。
