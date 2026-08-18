# Python 包目录与依赖边界

> Agent 内部设计材料；公开架构以 `docs/architecture.md` 为准。

```text
perf_benchmark/
  cli/            命令与用户输入适配
  application/    Preparation、Trial、Load Execution 编排及 bounded feed/allocation
  config/         严格配置模型与校验
  core/           纯领域模型、事件和运行时 DTO
  datasets/       canonical preparation、Profile、artifact 与 tokenization
  engine/         唯一 Trial 调度循环与状态机
  protocols/      协议编码、HTTP transport/client
  results/        专用事实、投影、报告与同步
```

主要依赖方向为 `cli -> application/config`、`application -> datasets/engine/protocols/results`，
以及 `datasets|engine|protocols|results -> core`。`core` 只依赖标准库。

| 职责 | canonical module | interface |
|---|---|---|
| Workload Preparation | `application.workload_preparer` | `WorkloadPreparer.prepare(...)` |
| Preparation Route | `datasets.preparation` | `DatasetPreparer.prepare(...)` |
| Profile discovery | `datasets.preparation.profiles` | `ProfileDefinition` / `ProfileCatalog` |
| Selection/Prepared Workload | `application.selection_assembly` | canonical Selection and Prepared Workload publication |
| Trial Allocation | `application.trial_allocation` | `SelectionAllocator` |
| Bounded runtime feed | `application.workload_feed` | async `WorkloadFeed` |
| Load loop | `engine.load_engine` | `LoadEngine.run_trial(...)` |
| Persisted facts | `results.ingestion` | `PersistedFactIngestion` |

`datasets.pipeline`、`datasets.io`、`datasets.adapters` 与 dataset plugin registry 已删除；不保留
导入别名或兼容 facade。可复用的 recipe mapper 是 Profile 实现细节，不是配置层。
