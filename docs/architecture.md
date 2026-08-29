# 架构

`perf-benchmark` 把一次 Benchmark Run 分成三个阶段：准备工作负载、执行负载、处理结果。运行时只消费冻结的执行计划，不重新解释源数据或配置。

## 端到端流程

```mermaid
flowchart LR
    A["YAML / CLI / TUI"] --> B["EffectiveConfig"]
    B --> B2["Plugin Activation → typed Binding"]
    B2 --> C["Workload Preparation"]
    C --> D["Prepared Dataset"]
    D --> E["Selection + Trial Allocation"]
    E --> F["ExecutionPlan"]
    F --> G["WorkloadFeed"]
    G --> H["LoadEngine"]
    H --> I["Protocol Client"]
    I --> J["LLM Service"]
    H --> K["Persisted Run Facts"]
    K --> L["Result Projection"]
    L --> M["Console / HTML / CSV / XLSX / MySQL"]
```

## 分层

| 包 | 职责 | 不负责 |
| --- | --- | --- |
| `config` | 严格 YAML、Benchmark Definition、跨字段校验 | CLI 展示、运行调度 |
| `core` | 领域类型、事件、资源身份、运行协议 | HTTP、SQLite、文件格式、Pydantic |
| `datasets` | Loading、Profile Normalizer、prepared snapshot、selection | Trial 调度、报告 |
| `scheduling` | `ready_selection`、有界分布、确定性随机流 | 网络执行 |
| `engine` | Logical Request、Attempt、Permit、Session、cancellation/retry；`LoadEngine.run_trial()` | payload 解析、结果报表 |
| `protocols` | Transport Runtime、请求编码、HTTP、SSE/非流式解码 | workload 选择、指标公式 |
| `results` | SQLite 事实、投影、指标、导出、MySQL outbox | 发起模型请求 |
| `plugins` | Catalog、Activation、typed `PluginBinding` 与 Host Contract；Protocol Plugin 做 wire 编解码 | scheduler 私有 policy、生命周期权威、Trial 循环 |
| `application` | 唯一组合根：准备、`ExecutionPlan`、`WorkloadFeed`、结果处理 | 定义底层领域事实 |
| `cli` / `tui` | 命令、Direct CLI、TUI Host（Chassis Run Host，不是 Catalog Plugin） | 核心业务逻辑 |

依赖由外向内：`cli -> application -> core`。`core` 不反向依赖 CLI、HTTP、SQLite 或报告。插件互不 import，只经 Host Contract 交接。

Plugin 有三个不混用的阶段：`PluginDescriptor` 表示已安装能力与 factory；`PluginActivation`
表示一次用户选择和规范化配置；`PluginBinding` 表示某个 Host Contract 已创建的 typed provider。
运行图只持有 Binding，不依赖 Catalog。Workload 内部的 arrival/admission/ready/think/context/error
使用 engine 私有 `PolicyBinding`，不是可安装 Plugin。

## 三个生命周期阶段

### 1. Workload Preparation

`WorkloadPreparer.prepare()`：校验 Definition；按 Dataset Plugin 身份绑定 Profile；Loader 按 `path` 自动分派（工厂不读源）；Profile Normalizer 得到 Canonical Dataset；PyArrow 写入或复用 Parquet Prepared Dataset；DuckDB 只做列式查询和临时 spill；Selection 生成完整 Execution Sequence；物化为 `units.parquet` / `turns.arrow`，并为每个 Trial 分配 warmup/measured 候选；产出不可变 `ExecutionPlan`。

### 2. Load Execution

五种 Trial mode（`closed-loop`、`open-loop`、`historical`、`fixed-active-sessions`、`session-request-rate`）都进入 `LoadEngine.run_trial()`。差异由 typed policy 表达。运行时经有界 `WorkloadFeed` 读取已准备数据。一次 Logical Request 可有多次 Attempt；retry 不新建 Logical Request。Session 同时最多一个 Turn。Permit 表达准入，不改变已分配 rank。

### 3. Result Processing

请求、Attempt、Session、Trial、事件和诊断先写入 SQLite。Trial 完成后再投影 metric 与质量结论。导出与 MySQL 是可重试后处理，不改原始事实。

## 关键约束

- 配置、组件图、Prepared Dataset、Selection 和 Trial Allocation 在执行前冻结。
- 内存上界由 batch、prefetch、queue、active sessions 和 in-flight 控制，不随数据集总量线性增长。
- 相同输入、有效配置、seed 和资源身份应得到相同准备与选择顺序。
- runtime 不猜 Dataset Profile，不在运行中切换 protocol 或 scheduler。
- prompt、响应正文、凭据默认不进日志和持久化事实。
- Prepared 产物只发布 Parquet、Arrow IPC 和原子 metadata；DuckDB 临时库用完即删。
- SQLite schema `perf-benchmark-results-v12` 是本地唯一结果事实源；报告不从控制台摘要反推。

## 主要源码入口

| 场景 | 入口 |
| --- | --- |
| CLI | `perf_benchmark/cli/runtime.py` |
| Run 编排 | `perf_benchmark/application/benchmark.py` |
| Definition | `perf_benchmark/config/benchmark_definition.py` |
| 工作负载准备 | `perf_benchmark/application/workload_preparer.py` |
| 统一调度 | `perf_benchmark/engine/load_engine.py` |
| Plugin Catalog / Binding | `perf_benchmark/plugins/catalog.py` |
| Scheduler policy identity | `perf_benchmark/engine/policy_binding.py` |
| SQLite schema | `perf_benchmark/results/schema.py` |
| TUI Host | `perf_benchmark/tui/` |
