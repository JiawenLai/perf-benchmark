# 当前架构状态

本文记录 2026-08-02 工作树的架构状态。它面向维护者，结论以当前代码、架构门禁、
全量测试和真实 Ollama E2E 为依据；`bluemap/current-implementation-map.md` 是当前实现基线，`bluemap/`
其他文件保存规范性决策和仍有价值的验收证据。

完整的流程、模块、时序、数据流和状态图见
[架构与运行流程](../../bluemap/architecture-diagrams.md)。

## 总体结论

当前架构已经从“多个模式各自编排”收敛为一条可追溯主流程，核心模块的 seam 基本清晰：

```text
EffectiveConfig + frozen ComponentGraph
  -> prepared dataset + frozen Selection
  -> Trial plan + frozen scheduling resolution
  -> TrialPhaseExecutor.execute(...)
  -> WorkloadFeed -> LoadEngine.run_trial(...)
  -> PersistedFactIngestion
  -> TrialProjection / RunProjection
  -> Reporter / Exporter / Result Sink
```

定性评价是“结构健康、尚未完全收口”。统一 Trial 执行、有界 feed、事实摄取、原子投影和
Post-process Execution 都已经成为有真实职责的深模块；但代码量预算已接近上限，并存在几处
实现、ADR 与历史验收叙述尚未完全一致的问题。在这些问题关闭前，不宜把当前状态描述为
“架构重构全部完成”。

## 已形成的深模块

| 模块 | 主要 interface | 深度与 locality |
|---|---|---|
| 数据准备 | `DatasetPipeline.prepare(...)` | reader、adapter、transform、builder、staging/prepared 原子提交和缓存指纹集中在一条有界管线 |
| 运行数据供给 | `WorkloadFeed` 的 async fetch/diagnostics/close | rank window、cycle、count/MB 上限、只读 SQLite 和线程隔离由 feed 统一拥有 |
| 调度解析 | `resolve_scheduling_resolution(...)`、`resolve_trial_input(...)` | 五种 workload 的 mapping、binding order、identity、limits 和 policy construction 集中解析 |
| Trial 调度 | `LoadEngine.run_trial(...)` | 唯一 async loop 拥有 clock、command apply、Attempt、timer、drain、cancellation 和确定性事件顺序 |
| Trial 阶段 | `TrialPhaseExecutor.execute(...)` | request warmup、first-turn warmup、measured、feed/publisher/persistence/cleanup 共用同一生命周期 |
| 事实写入 | `PersistedFactIngestion` | Run/Trial lifecycle 和有界异步 event writer 集中，不负责展示投影 |
| Trial 投影 | `TrialProjection.project(...)` | 从持久化事实重算 summary、quality、metric points，并与 completed 状态原子提交 |
| 后处理 | `PostProcessExecutions` | export、remote sync、outbox retry 使用 append-only execution 事实，不改写原 Run |

删除任一上述模块都会使生命周期、上限、事务或顺序知识重新散回多个调用方，说明这些模块
已经在提供实际 leverage，而不是简单透传。

## 关键架构约束

- `core` 只依赖标准库和 `core` 自身；`engine` 不拥有 SQLite、HTTP 或 CLI adapter。
- 五种 workload 只有一个 Trial 执行 interface，不允许恢复模式专属 async loop。
- prepared dataset 和 Selection 在 Trial 前冻结；runtime 只通过 async `WorkloadFeed` 读取。
- 同 tick completion、timer、Permit 和 input 的顺序由 engine 固定，policy 只能返回 typed command。
- SQLite 保存事实；报告、远端投影和质量判定从事实与 versioned metric points 读取。
- 阻塞的 SQLite、prepared feed 和投影工作必须位于明确线程 seam。

这些约束由 `tests/test_import_boundaries.py`、`tests/test_unified_load_engine.py`、
`tests/test_prepared_workload_feed.py`、`tests/test_config_and_application.py`、
`tests/test_fixed_sweep_assembly.py`、`tests/test_independent_single_run.py`、
`tests/test_fact_ingestion.py` 和 `tests/test_trial_projection.py` 等测试保护。

## 当前风险与未收口项

### 1. 代码量门禁处于红区

当前 AST-normalized 数量与工作树门禁如下：

| 范围 | 当前 | 门禁 | 余量 |
|---|---:|---:|---:|
| production | 11521 | 11530 | 9 |
| core + engine + application | 4579 | 4590 | 11 |
| datasets | 2571 | 2600 | 29 |
| protocols | 698 | 700 | 2 |
| results | 1596 | 1600 | 4 |

这些数字仍通过测试，但已经不能承担正常功能增长。本轮净值审计删除了浅层 Trial state adapter，
并移除了 `ComponentGraph` 中无类型的 scheduling payload，共回收 17 个 AST-normalized 行。旧
`11400/4500` 门禁制定时实测为 `11393/4497`，只有 `7/3` 行余量；强制恢复旧值会删除已经通过
外部行为验收的冻结调度、prepared Trial 生命周期、runtime 引用审计或原子事实投影职责。
ADR-0002 因此正式把门禁修订为 `11530/4590`，只保留 `9/11` 行余量。阈值冲突已经关闭，
但预算仍处于红区；后续功能必须先回收实现体积，不能再次直接提高阈值。

### 2. schema v4 需要正式架构决策

当前代码把 canonical result schema 从 v3 提升到 v4，在 `trials` 中增加冻结的 projection policy、
projection contract/formula version 和 steady duration。这样可以让 Trial projection 只依赖持久化事实，
方向合理；但 deep-module 规格和历史验收文档曾声明“SQLite schema 不变”。当前用户文档按实际
schema v4 描述，设计验收材料仍需要单独完成决策闭环。

### 3. 一个 interface 仍泄漏迁移细节

- `TrialProjection.project(...)` 同时接受新的 `TrialProjectionRequest` 和旧的字符串/关键字调用形状。

`ComponentGraph.scheduling_resolution: object | None` 已删除，canonical Trial 组装路径显式传递冻结的
`SchedulingResolution`。投影双调用形状不会破坏现有行为，但仍扩大了调用者必须理解的 interface；
按兼容性变更流程确认后，应迁移剩余调用方并删除旧入口。

### 4. 仍有一处反向兼容依赖

`perf_benchmark.results.reporting` 仍以 lazy facade 导入 CLI 的 `run_console`。生产调用已经直接使用
CLI canonical 路径，因此这个 facade 没有内部调用者；它与 `results -> core` 的依赖方向不一致，
也与“旧导入兼容门面已全部删除”的旧文档表述冲突。删除前需要按兼容性变更流程确认。

## 本轮已关闭的性能回归

100 请求场景曾出现客户端 CPU 门禁间歇失败。修复通过减少 runtime hot path 的
重复引用观测与 completion 扫描解决该问题，未改动 `30 µs/request` 预算。最终在隔离
进程中连续执行 100 次原 CPU 门禁，100 次全部通过；完整非 E2E 套件也已通过。
`test_capacity_trial_stays_within_runtime_interface_call_budget` 另外把 `run_trial(...)` 在
`runtime_state.py` 和 `runtime_types.py` 中的调用总量限制为 3000，与原 CPU 门禁共同
防止 hot path 退化。该问题已关闭，但两项门禁应继续保留。

## 下一轮改进优先级

1. 为 schema v4 补正式决策与兼容策略，统一代码、ADR、`bluemap/` 和发布说明；
2. 经兼容性确认后 contract `TrialProjection.project(...)` 的旧调用形状；
3. 经兼容性确认后删除 `results.reporting.run_with_console` 反向 facade；
4. 新功能优先深化现有 module，不新增并行 orchestration、store facade 或 workload loop。
