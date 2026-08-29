# Python 包目录与依赖边界

> Agent 内部设计材料；公开架构以 `docs/architecture.md` 为准。

```text
perf_benchmark/
  cli/            命令与用户输入适配
  application/    唯一 composition root；按 preparation/composition/execution/run/observability/hosts 分包
  config/         严格配置模型、Benchmark Definition 与校验
  core/           纯领域模型、事件和运行时 DTO（仅标准库）
  datasets/       canonical preparation、Chassis Profile catalog / Normalizer、artifact 与 tokenization
  engine/         kernel Trial 循环、policies、resolution、support；解释 Workload 编译计划
  scheduling/     selection/admission 规则、有界分布与确定性随机流
  protocols/      Transport Runtime、HTTP/SSE client 与媒体编解码
  results/        专用事实、投影、报告与同步
  resources/      运行时资源定位与 artifact 获取
  plugins/        Plugin Catalog、Typed Host Contracts 与按能力分组的注册/工厂
    host/          catalog.py、activation.py、contracts.py、discovery.py
    dataset/       一身份一包，继承 `dataset/contract.py` 的 DatasetPlugin
    workload|protocol|selection|delivery|observation|loader/
      contract.py          该能力自己的抽象 Plugin 类（不是统一 Plugin ABC）
      <plugin-identity>/   实例 Plugin：实现该家族抽象属性 + factory
      common/              同能力目录内的 packaging helper（不是 Plugin）
```

主要依赖方向为 `cli -> application/config`、`application -> datasets/engine/protocols/results/plugins`，
以及 `datasets|engine|protocols|results|scheduling -> core`。`core` 只依赖标准库。
`plugins/<capability>/<identity>/` 不得依赖另一 Plugin identity 包；共享实现只许放在同目录
`common/` 或 Chassis（`protocols/`、`engine/`、`datasets/` 等）。
**独立 = 配置与依赖独立**；多数工厂只编译 Host Contract，由 Chassis 执行（Protocol wire 逻辑例外）。

| 职责 | canonical module | interface |
|---|---|---|
| Workload Preparation | `application.preparation.workload_preparer` | `WorkloadPreparer.prepare(...)` |
| Preparation Route | `datasets.preparation` | `DatasetPreparer.prepare(...)` |
| Profile catalog + Normalizer | `datasets.preparation.profiles` | `ProfileDefinition`；Dataset Plugin 身份由各 `plugins/dataset/<id>/` 包注册 |
| Loader discovery | `datasets.preparation.loaders` + `plugins/loader` | `LoaderDefinition`；按后缀/URI 自动分派（非 Activation） |
| Selection/Prepared Workload | `application.preparation.selection_assembly` | canonical Selection and Prepared Workload publication |
| Trial Allocation | `application.preparation.trial_allocation` | `SelectionAllocator` |
| Bounded runtime feed | `application.preparation.workload_feed` | async `WorkloadFeed` |
| Load loop | `engine.kernel.load_engine` | `LoadEngine.run_trial(...)` |
| Scheduler private policy | `engine.policy_binding` + `engine.resolution.workload` | `PolicyBinding`；不是 Plugin |
| Transport Runtime | `protocols.transport` | Chassis-owned request dispatch/cancellation |
| Plugin Catalog | `plugins.host.catalog` | `IndependentPluginCatalog` |
| Persisted facts | `results.ingestion` | `PersistedFactIngestion` |

`datasets.pipeline`、`datasets.io`、`datasets.adapters`、根目录业务模块与旧 `plugin_catalog` /
`plugin_contracts` 路径已删除；不保留导入别名或兼容 facade。可复用的 recipe mapper 是 Profile
实现细节，不是配置层。
