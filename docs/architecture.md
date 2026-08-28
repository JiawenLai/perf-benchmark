# 架构

`perf-benchmark` 是一个有界内存的 LLM 推理压测引擎。它把一次 Benchmark Run 分成三个阶段：准备工作负载、执行负载、处理结果。运行时只消费冻结的执行计划，不重新解释源数据或配置。

## 端到端流程

```mermaid
flowchart LR
    A["YAML / CLI / TUI"] --> B["EffectiveConfig"]
    B --> C["Workload Preparation"]
    C --> D["Prepared Dataset"]
    D --> E["Selection + Trial Allocation"]
    E --> F["Execution Plan"]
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
| `config` | 严格 YAML 模型、Benchmark Definition、默认值、跨字段校验 | CLI 展示、运行调度 |
| `core` | 领域类型、事件、资源身份、运行协议 | HTTP、SQLite、文件格式、Pydantic |
| `datasets` | 固定 Loading、Chassis Profile Normalizer、prepared snapshot、selection | Trial 调度、报告 |
| `scheduling` | selection/ready-selection 规则、有界分布、确定性随机流 | 网络执行 |
| `engine` | Logical Request、Attempt、Permit、Session、cancellation/retry；解释 Workload 编译计划 | payload 解析、结果报表 |
| `protocols` | Transport Runtime、请求编码、HTTP、SSE/非流式响应解码 | workload 选择、指标公式 |
| `results` | SQLite 事实、投影、指标、报告、导出、MySQL outbox | 发起模型请求 |
| `plugins` | Catalog、Typed Host Contracts；多数工厂只编译 Contract（Dataset 按身份绑定 Profile；Workload 编译调度计划）；Protocol 例外持有 wire 运行时 | Chassis 生命周期、事实权威、Profile Normalizer 执行、Trial 循环 |
| `application` | 唯一组合根；连接准备、执行和结果处理 | 定义底层领域事实 |
| `cli` | 命令解析、配置覆盖、终端展示、退出码 | 核心业务逻辑 |

依赖方向由外向内：`cli -> application -> core`。`application` 可以组装其他模块，但 `core` 不反向依赖 CLI、HTTP、SQLite 或报告。

**插件独立 ≠ 代码都在 `plugins/`**：插件互不 import、只经 Typed Host Contract 交接；多数插件工厂只编译配置，由 Chassis（`datasets` / `engine` / `results`）执行。Protocol 是主要例外，wire 编解码在插件包内。

## 三个生命周期阶段

### 1. Workload Preparation

`WorkloadPreparer.prepare()` 完成以下工作：

1. 严格校验配置；按 Dataset Plugin 身份绑定 Profile，并解析 `path` 数据源定位。
2. 解析并冻结 protocol、scheduler、middleware、observer、reporter 等组件绑定。
3. 固定 Loading 按 path 加载（或 generation 合成），经 Profile Normalizer 得到 Canonical Dataset；Dataset Plugin 的 `factory()` 不读源。
4. 通过 PyArrow 分批写入或复用 Parquet Prepared Dataset；DuckDB 只负责列式查询和临时 spill。
5. 执行 selection，生成完整 Execution Sequence。
6. 将 Selection 物化为 `units.parquet` 和 `turns.arrow` Prepared Workload，并为每个 Trial 分配独立的 warmup/measured candidate 集合。
7. 生成不可变的 `ExecutionPlan`。

### 2. Load Execution

所有五种 Trial mode 都进入同一个 `LoadEngine.run_trial()` 循环。差异由 typed policy 和 limits 表达，不存在每种模式各自维护的 runner。

运行时通过有界 `WorkloadFeed` 读取已准备的数据；一次 Logical Request 可以产生多个 Attempt，retry 不会创建新的 Logical Request。Session 同一时间最多执行一个 Turn。

### 3. Result Processing

请求、Attempt、Session、Trial、事件和诊断先写入 SQLite 原始事实。Trial 完成后再从事实计算 metric points、质量结论和报告。导出与 MySQL 同步是可重试的后处理，不修改原始执行事实。

## 关键约束

- 配置、组件图、Prepared Dataset、Selection 和 Trial Allocation 在执行前冻结。
- 内存上界由 batch、prefetch、queue、active sessions 和 in-flight limits 控制，不随数据集总量线性增长。
- 相同输入、有效配置、seed 和资源身份应得到相同的准备与选择顺序。
- runtime 不自动猜 Dataset Profile，不在运行中切换 protocol 或 scheduler。
- prompt、响应正文、凭据默认不进入日志和持久化事实。
- Prepared Dataset 与 Prepared Workload 只发布 Parquet、Arrow IPC 和原子 metadata，不使用 SQLite。
- DuckDB 是准备期查询和临时 spill 引擎，不是持久化产物；临时数据库在操作结束后删除。
- SQLite v11 只属于 Result Facts，是本地唯一事实源；报告不从控制台摘要反推。

## 主要源码入口

| 场景 | 入口 |
| --- | --- |
| CLI | `perf_benchmark/cli/runtime.py` |
| Run 编排 | `perf_benchmark/application/benchmark.py` |
| 配置模型 | `perf_benchmark/config/models.py` |
| Benchmark Definition | `perf_benchmark/config/benchmark_definition.py` |
| 组件冻结 | `perf_benchmark/application/components.py` |
| 工作负载准备 | `perf_benchmark/application/workload_preparer.py` |
| Trial 组装 | `perf_benchmark/application/trial_assembly.py` |
| 统一调度 | `perf_benchmark/engine/load_engine.py` |
| Plugin Catalog | `perf_benchmark/plugins/catalog.py` |
| Protocol Plugin | `perf_benchmark/plugins/protocol/<identity>/` |
| 协议传输底座 | `perf_benchmark/protocols/transport.py` |
| SQLite schema | `perf_benchmark/results/schema.py` |
| 指标目录 | `perf_benchmark/results/metric_catalog.py` |
| Web 控制面 | `perf_benchmark/application/web_dashboard.py` |
| TUI Host | `perf_benchmark/tui/` |
