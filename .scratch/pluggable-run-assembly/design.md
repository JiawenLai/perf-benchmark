# 可插拔 Run 装配架构设计草案

> 状态：设计已确认，待转为正式规格并按 tracer-bullet 分片实现。
> 本文档是已确认的实现边界与配置语义，正式规格和验收任务将依此拆分。

## 1. 目标

`perf-benchmark` 应像一辆可装配的汽车：执行生命周期和安全不变式构成固定底盘，
确实需要变化的行为在 Run 开始前通过明确的强类型 Slot 绑定 Plugin。

目标不是让每个函数都可替换，而是让常见扩展保持局部性：

- 新增一种物理数据格式，不需修改规范化、选择、调度和报告；
- 新增一种数据集内部 schema，不需修改物理 I/O 和 HTTP 协议；
- 可按顺序组合多个数据选择规则，且不在 Python 内存中物化全量数据；
- 数据选择与最终发送顺序可独立变化；
- 可选择不同预热策略，但不建第二套运行引擎；
- workload、protocol、展示、导出和远端投递都在各自正确的 seam 扩展；
- 实际选中的 Plugin 名称、版本、有效配置和顺序全部冻结，保证可复现。

## 2. 命名规则

以下决策已确认：

- 每个契约类型都以 `Slot` 结尾；
- 每个具体实现都以 `Plugin` 结尾；
- `PluginSpec` 表示 catalog 中可供选择的 Plugin 定义；
- `PluginBinding` 表示本次 Run 选中并冻结的 Plugin、版本、配置和顺序；
- `ComponentGraph` 保存本次 Run 的全部有序 `PluginBinding`；
- 代码和 manifest category 都使用 Slot 术语；
- 不保留旧契约名和旧 category 的兼容别名。

例如：

```text
DatasetReaderSlot          <- JsonlReaderPlugin
RecordAdapterSlot          <- ShareGptAdapterPlugin
SelectorSlot               <- InputTokenRangeSelectorPlugin
WarmupPlannerSlot          <- RequestCountWarmupPlugin
ProtocolClientSlot         <- OpenAIChatProtocolPlugin
ExporterSlot               <- HtmlExporterPlugin
```

配置保持业务化命名：

```text
配置表路径 = Slot
kind           = 绑定到该 Slot 的 Plugin
其他字段       = 该 Plugin 的严格配置
```

用户不需写通用的 `slot = ...` 或 `plugin = ...` 字段。

## 3. 完整执行主线

建议的完整 Run 生命周期如下：

```text
加载并严格校验配置                              [固定]
-> bootstrap 并冻结 Plugin catalog                 [固定]
-> 解析并冻结本次 Run ComponentGraph              [固定]
-> target 和 tokenizer preflight                       [固定]
-> DatasetReaderSlot
-> RecordAdapterSlot
-> DatasetTransformSlot
-> WorkloadBuilderSlot
-> 构建、校验、指纹化并发布 prepared dataset        [固定]
-> TrialPlannerSlot
-> SelectorSlot（0..N 个有序绑定）
-> OrdererSlot（1 个绑定）
-> 全 Run 范围分配互斥的 warmup/measured 数据       [固定]
-> WarmupPlannerSlot
-> WorkloadControllerSlot 及强类型调度 Policy Slot
-> ProtocolClientSlot
-> RequestMiddlewareSlot
-> ResponseObserverSlot
-> 执行 warmup、steady 和 drain phase                    [固定]
-> 持久化 canonical SQLite 事实                         [固定]
-> 指标投影与质量判定                                  [固定]
-> ReporterSlot / ExporterSlot / ResultSinkSlot
-> 资源清理与终态                                         [固定]
```

上述顺序表达的是责任归属，不完全等同于对象构建时间。例如 `WarmupPlannerPlugin`
在数据准备前就会解析进 `ComponentGraph`，但它只能在 Trial 需求和 eligible 数量明确后
计算该 Trial 的预热需求。

## 4. 完整 Slot 清单

### 4.1 数据准备

| Slot 契约 | 绑定数 | 内建 Plugin 示例 | 配置路径 |
|---|---:|---|---|
| `DatasetReaderSlot` | 1 | `JsonReaderPlugin`、`JsonlReaderPlugin`、`DirectoryReaderPlugin`、`ParquetReaderPlugin`、`HuggingFaceReaderPlugin` | `[dataset.reader]` |
| `RecordAdapterSlot` | 1 | `OpenAIMessagesAdapterPlugin`、`ShareGptAdapterPlugin`、`LoogleAdapterPlugin`、`OpenQaAdapterPlugin` | `[dataset.adapter]` |
| `DatasetTransformSlot` | 0..N | 过滤、脱敏、字段补齐、输出上限覆盖 | `[[dataset.transforms]]` |
| `WorkloadBuilderSlot` | 1 | `IndependentRequestBuilderPlugin`、`ConversationTraceBuilderPlugin` | `[dataset.builder]` |

职责边界：

- Reader 处理物理载体，以有界内存输出带 source reference 的原始记录；
- Adapter 解释记录内部的数据集 schema，输出 canonical model input；
- Transform 按冻结顺序做单记录变换，不得保留全量数据；
- Builder 使用外存算法构建独立请求 workload unit 或 conversation trace。

Reader 与 Adapter 正交：JSON、JSONL、Directory 是物理载体；ShareGPT、Loogle、OpenQA 和
OpenAI Messages 是记录语义。线上 HTTP 协议属于独立的 `ProtocolClientSlot`。

### 4.2 Trial 与数据规划

| Slot 契约 | 绑定数 | 内建 Plugin 示例 | 配置路径 |
|---|---:|---|---|
| `TrialPlannerSlot` | 1 | `SingleTrialPlannerPlugin`、`SweepTrialPlannerPlugin` | `[trials]` |
| `SelectorSlot` | 0..N，有序 | `AllSelectorPlugin`、`InputTokenRangeSelectorPlugin`、`FirstSelectorPlugin`、`PerGroupQuotaSelectorPlugin`、`StableRandomSelectorPlugin` | `[[selection.selectors]]` |
| `OrdererSlot` | 1 | `PreserveOrdererPlugin`、`HistoricalStartOrdererPlugin`、`StableRandomOrdererPlugin`、`CompositeOrdererPlugin` | `[selection.orderer]` |
| `WarmupPlannerSlot` | 1 | `DisabledWarmupPlugin`、`RequestCountWarmupPlugin`、`RequestRatioWarmupPlugin`、`FirstTurnWarmupPlugin` | `[warmup]` |

`TrialPlannerSlot` 已确认为公开 Slot，只绑定 `SingleTrialPlannerPlugin` 或
`SweepTrialPlannerPlugin`。Adaptive 是 Sweep Plugin 的一种运行模式，不是独立 Plugin。
Trial Planner 只规划 Trial 序列及 Trial 级参数，不拥有最终 measured 数量。

### 4.3 调度与协议

| Slot 契约 | 绑定数 | 内建 Plugin 示例 | 配置路径 |
|---|---:|---|---|
| `WorkloadControllerSlot` | 1 | 固定并发、请求率、历史回放、固定活跃会话、会话请求率 | `[workload]` |
| `ArrivalPolicySlot` | 按 workload 绑定 1 个 | capacity、Poisson、historical | `[workload]` 内部 |
| `AdmissionPolicySlot` | 按 workload 绑定 1 个 | always admit、weighted ready/new、fixed session arrival | `[workload]` 内部 |
| `ReadySelectionPolicySlot` | 按 workload 绑定 1 个 | FIFO、round robin | `[workload]` 内部 |
| `ThinkTimePolicySlot` | Session workload 绑定 1 个 | zero、fixed、distribution、recorded gap | `[workload]` 内部 |
| `ContextPolicySlot` | Session workload 绑定 1 个 | recorded、append actual output | `[workload]` 内部 |
| `ErrorPolicySlot` | 1 | retry、end Session、abort Trial | `[workload]` 内部 |
| `ProtocolClientSlot` | 1 | OpenAI Chat、Completions、MindIE、KTS、Mistral | `[target.protocol]` |
| `RequestMiddlewareSlot` | 0..N，有序 | request headers、timeout | `[[target.middlewares]]` |
| `ResponseObserverSlot` | 0..N，有序 | first output、token timing | `[[target.observers]]` |

调度 Plugin 只能读取 immutable snapshot 并返回封闭的强类型 command，不得直接修改 runtime
queue、timer、Session map、task 或持久化状态。

### 4.4 事实与输出

| Slot 契约 | 绑定数 | 内建 Plugin 示例 | 配置路径 |
|---|---:|---|---|
| `ReporterSlot` | 0..N，有序 | console | `[[results.reporters]]` |
| `ExporterSlot` | 0..N，有序 | HTML、CSV、XLSX | `[[results.exporters]]` |
| `ResultSinkSlot` | 0..N，有序 | MySQL 远端投递 | `[[results.sinks]]` |

canonical SQLite 事实持久化是强制底盘行为，不是可竞争覆盖的 Plugin。
`ResultSinkPlugin` 只能在 benchmark 热路径之后消费已提交事实。
内部事件发布与分发机制保留，但不暴露公开 `EventSubscriberSlot` 或
`[[results.subscribers]]`。canonical SQLite 事实写入和在线指标计算都是不可关闭的
固定消费者。旧 `first-turn-state` subscriber 随 first-turn warmup 状态传递一起删除。
progress 继续读取已持久化事实，不做事件 Subscriber Plugin。

`ReporterSlot` 在 `run` 完成并提交指标后自动执行。`ExporterSlot` 支持两种入口：

- `run` 完成后，按 TOML `[[results.exporters]]` 的顺序自动执行；
- 显式 post-run `export` CLI，完全通过 `--db`、`--run-id`、`--format`、`--output`
  等命令行参数执行，不支持 `export --config`。

两种入口复用同一 Exporter Plugin 注册表和严格配置模型，且只读 canonical SQLite
事实。`run` 入口的 Exporter Plugin 配置只来自 TOML；显式 `export` 入口的
Exporter Plugin 配置只来自 CLI 参数。两者不混合配置来源。
每次自动或显式导出都持久化 Plugin、版本、有效配置、产物路径、产物哈希和执行状态。

```bash
# Run 完成后自动按 TOML 顺序导出。
python -m perf_benchmark run --config case.toml

# 针对已有事实库，通过 CLI 参数显式选择并执行 Exporter Plugin。
python -m perf_benchmark export \
  --db results/run.db \
  --run-id RUN_ID \
  --format html \
  --output results/report.html
```

## 5. 固定底盘责任

以下行为明确不做成可替换 Slot：

- 配置严格解析与跨字段校验；
- Plugin discovery/bootstrap、catalog freeze 和 `ComponentGraph` freeze；
- prepared dataset 原子发布、缓存身份和生命周期；
- immutable Selection 产物及其追溯事实；
- 全 Run 范围的 Warmup Unit 与 Measured Unit 互斥；
- phase 顺序、cancellation、failure precedence、drain 和 cleanup；
- canonical result SQLite schema 及事实语义；
- 指标公式、公式版本和投影事务；
- 敏感数据脱敏，以及禁止记录 prompt、response 正文和 secret；
- 资源上界，以及 Trial 运行期只读冻结数据的规则。

Plugin 不能绕过这些不变式。固定主流程负责创建与清理临时 SQLite relation、校验
Plugin 输出、应用 scheduler command、持久化事实和记录 diagnostics。

## 6. 配置形状

已确认的配置原则：

```text
配置表路径 = Slot
kind           = 绑定的 Plugin
其他字段       = 该 Plugin 的严格配置
```

单绑定 Slot 使用普通 TOML table；有序多绑定 Slot 使用 array of tables。

```toml
[dataset]
path = "data/sharegpt.jsonl"
work_dir = "work"
memory_budget_mb = 512

[dataset.reader]
kind = "jsonl"

[dataset.adapter]
kind = "sharegpt-multi"

[[dataset.transforms]]
kind = "fixed-output-tokens"
output_tokens = 128

# 可省略，由 workload capability 解析。
[dataset.builder]
kind = "conversation-trace"

# TrialPlannerSlot：固定 Sweep。
[trials]
kind = "sweep"
concurrencies = [1, 8, 16]
length_pairs = [[512, 128], [2048, 256]]

[selection]
measured_count = 1000
measured_allocation = "disjoint"

[[selection.selectors]]
kind = "input-token-range"
minimum = 512
maximum = 512

[[selection.selectors]]
kind = "first"
limit = 5000

[[selection.selectors]]
kind = "stable-random"
seed = 2024

[selection.orderer]
kind = "historical-start-time"

[warmup]
kind = "request-count"
count = 100
concurrency = 8

[workload]
kind = "fixed-concurrency"
concurrency = 32
on_exhaustion = "stop"

[target]
base_url = "http://localhost:8000"
model = "model-name"

[target.protocol]
kind = "openai-chat"
endpoint = "/v1/chat/completions"
stream = true
timeout_s = 3600

[[target.middlewares]]
kind = "request-headers"

[[target.observers]]
kind = "first-output"

[results]
database = "results/run.db"
queue_size = 1000
batch_size = 200

[[results.reporters]]
kind = "console"

[[results.exporters]]
kind = "html"
output = "results/report.html"

[[results.sinks]]
kind = "mysql"
host = "mysql.example"
database = "benchmark"
```

`TrialPlannerSlot` 统一使用 `[trials]`，并由 `kind` 选择 Plugin。三种已确认的
形状为：

```toml
# Single：默认，可完全省略。
[trials]
kind = "single"
```

```toml
# 固定 Sweep。
[trials]
kind = "sweep"
concurrencies = [1, 8, 16]
length_pairs = [[512, 128], [2048, 256]]
```

```toml
# Adaptive Sweep。
[trials]
kind = "sweep"
mode = "adaptive"
concurrencies = [1, 8, 32, 64]
search_method = "interpolated"
concurrency_tolerance = 1
threshold_tolerance_pct = 5
```

`SweepTrialPlannerPlugin` 使用 `mode = "fixed" | "adaptive"`，默认为 `fixed`。
Adaptive 模式下 `concurrencies` 表示初始搜索点。旧 `auto_tune` 字段删除。
`units_per_trial` 从 Trial 规划配置中删除，measured 数量一律归 `selection` 所有。
`length_pairs` 只属于固定 Sweep；Adaptive 模式与 length pair 组合仍按当前能力禁止。

目前已确认的默认 Plugin 解析规则：

- 省略 `dataset.reader`：根据文件、目录或显式非文件 source 严格推导；
- 省略 `dataset.builder`：根据 independent/Session workload capability 解析；
- 省略 `trials`：绑定 `SingleTrialPlannerPlugin`；
- 省略 `selection.selectors`：绑定 `AllSelectorPlugin`；
- 省略 `selection.orderer`：绑定 `PreserveOrdererPlugin`；
- 省略 `warmup`：独立请求 workload 默认 1 条、1 并发 request warmup；Session workload 默认
  1 条、1 并发 first-turn warmup；
- 省略 `target.protocol`：绑定 `OpenAIChatProtocolPlugin`；
- `dataset.adapter` 必须显式配置，因为不能猜测数据集记录语义。

所有默认值在执行前都必须展开为具体 `PluginBinding`，并进入 effective config、相关缓存/
追溯身份和 Run manifest。

## 7. Selector 组合

### 7.1 Slot 契约

`SelectorSlot` 支持有序多绑定。每个 `SelectorPlugin` 只操作由固定 Selection 工作流管理的
磁盘候选 relation：

```text
candidate input relation -> SelectorPlugin -> candidate output relation
```

Selector Plugin：

- 必须保留 `unit_id`；
- 可以过滤候选记录；
- 可以实施中间全局 `limit` 或每组 quota；
- 可以生成或替换稳定 selection priority/rank；
- 可以增加有界审计 metadata；
- 不得修改 prepared dataset；
- 不得读取 prompt 或 response 正文；
- 不得改变 conversation 内部 Turn 顺序；
- 不得在 Python 内存中物化全部 candidates。

固定工作流负责创建、校验和清理每个临时 relation。Plugin 名、版本、配置、顺序、
`before_count` 和 `after_count` 进入 diagnostics 和 provenance。

### 7.2 数量语义

`selection` 是最终 measured 数量的唯一所有者。可使用固定数量：

```toml
[selection]
measured_count = 1000
```

或：

```toml
[selection]
measured_count = "all"
```

也可使用并发倍数：

```toml
[selection]
measured_count_multiplier = 10
```

对每个固定或 Adaptive Sweep Trial：

```text
effective_measured_count = trial_concurrency * measured_count_multiplier
```

例如并发为 1、8、16 时，分别测试 10、80、160 条。Adaptive 动态产生并发 13 时直接
测试 130 条，不进行数量插值。

`measured_count` 的类型为 `PositiveInt | Literal["all"]`；`measured_count_multiplier` 的类型
为 `PositiveInt`。两者互斥，都未配置时默认为 `measured_count = "all"`。
`measured_count_multiplier` 只能用于 `SweepTrialPlannerPlugin` 的 fixed-concurrency workload。
旧 `units_per_trial` 单值、数组以及数量线性插值配置全部删除，不保留兼容。
Selector Plugin 不拥有最终 measured 数量。

Measured Unit 在多个 Trial 之间的分配方式也由 `selection` 配置：

```toml
[selection]
measured_count_multiplier = 10
measured_allocation = "disjoint"
```

`measured_allocation` 的类型为 `Literal["reuse", "disjoint"]`，默认为 `"disjoint"`：

- `reuse`：不同 Trial 可以复用同一 Measured Unit；
- `disjoint`：不同 Trial 的 Measured Unit 必须完全不重叠。

该配置只约束 Measured Unit。Warmup Unit 始终全 Run 互斥，且永远不能成为
Measured Unit。多 Trial 时 `measured_count = "all"` 与 `measured_allocation = "disjoint"`
互斥，必须在配置解析阶段报错。

Selector 自身可以有 `limit` 或每组 quota，因为它们限制的是中间候选池：

```toml
[[selection.selectors]]
kind = "first"
limit = 5000
```

它表示“只有前 5000 个候选继续进入后续 Selector Plugin”，不表示 Trial 最终测试 5000 条。

### 7.3 配置期校验

仅依赖配置就能确定的矛盾，必须在 Pydantic 解析阶段失败。例如 Selector 最多保留 500 条，
但 measured 与 warmup 显式要求 1100 条，错误必须指出确切路径和数值：

```text
selection.selectors[1].limit=500 无法满足 required_units=1100：
warmup.count=100 + selection.measured_count=1000。
请将 selection.selectors[1].limit 提高至至少 1100，
或减少 warmup.count / selection.measured_count。
```

所有 Selector 位置都必须校验；所有 `limit` 和 quota 都必须是正整数，`0` 直接拒绝。
链中所有静态可知上限的最小值，用于配置期可行性校验。每组 quota 的最终数量依赖真实 group
数，只能在 prepared-data preflight 阶段准确校验。

### 7.4 数据期校验与诊断

每个 Selector Plugin 记录 `before_count` 和 `after_count`。当当前剩余量低于显式需求时，立即
输出告警，但继续执行剩余 Selector，以生成完整诊断。

整条 Selector 链执行完成后，如果最终仍不足，在发送任何网络请求前统一失败。错误必须包含：

- 具体 `trial_id`；
- 输入 token 条件；
- 每个 Selector Plugin 的前后数量；
- warmup 需求和 measured 需求；
- 最终缺口；
- 建议调整的确切配置项。

当 `measured_count = "all"` 时，先预留该 Trial 的 warmup 需求，所有剩余 eligible unit 归入
measured。只有连 warmup 需求都无法满足时才失败。

## 8. Orderer 组合

`OrdererSlot` 只绑定一个 Plugin，并输出唯一的最终确定性 rank。简单 Plugin 包括 preserve、
historical-start-time 和 stable-random。

多个排序条件通过一个 `CompositeOrdererPlugin` 表达，不通过多个 Plugin 反复重排同一份数据：

```toml
[selection.orderer]
kind = "composite"

[[selection.orderer.keys]]
kind = "historical-start-time"
direction = "ascending"

[[selection.orderer.keys]]
kind = "stable-random"
seed = 2024
```

排序键按声明顺序构成一个有优先级的全序：后面的键只在前面的键相同时破除平局。固定流程
总是追加 `unit_id` 作为最终确定性 tie-breaker。Orderer Plugin 不得改变已选集合。

## 9. Warmup 语义

### 9.1 Plugin 集合与配置

`WarmupPlannerSlot` 已确认为公开 Slot。它只负责规划 warmup，不直接读 SQLite、不发送 HTTP、
不修改 Selection，也不接管 `LoadEngine`。

内建 Plugin：

```toml
[warmup]
kind = "disabled"
```

```toml
[warmup]
kind = "request-count"
count = 100
concurrency = 8
```

```toml
[warmup]
kind = "request-ratio"
ratio = 0.1
concurrency = 8
```

```toml
[warmup]
kind = "first-turn"
count = 100
concurrency = 8
```

已确认约束：

- `request-count` 和 `request-ratio` 只支持 independent-request workload；
- `first-turn` 只支持 Session workload；
- `first-turn.concurrency` 同时是最大活跃预热 Session 数和最大 in-flight 首轮请求数；
- 任意 warmup 请求失败，该 Trial 失败；
- warmup 使用该 Trial 的输入 token 条件和最终输出 `max_tokens`；
- 本次不新增 staircase warmup。

### 9.2 独立请求预热

Warmup Unit 与 Measured Unit 必须分开。被 request warmup 发送过的 workload unit，在同一 Run
的任何 measured execution 中都不得再次发送。

### 9.3 first-turn 预热

当前“预热第一轮，正式阶段继续同一 Session”的语义被替换为：

- first-turn warmup 为该 Trial 选择独立的 warmup Session cohort；
- 每个 warmup Session 只发送第一个 Turn；
- warmup 完成后丢弃这些 Session；
- warmup 实际输出不用于播种 measured Session context；
- measured 使用完全独立的 Session cohort，从它们自己的第一轮开始；
- 删除旧 first-turn state handoff 和 `append-actual-output` 限制。

由于 warmup Session cohort 整体丢弃，其中任何 Turn 都不进入 measured execution。

### 9.4 Trial 与 Run 数据分配

- warmup 是 Trial 级的，因为 Sweep 的不同 Trial 可能使用不同输入长度和输出上限；
- 不同 Trial 的 Warmup Unit 不重叠；
- 同一 Run 中，任何 Warmup Unit 都不得成为任何 Trial 的 Measured Unit；
- `selection.measured_allocation` 只约束 Measured Unit 之间的复用，默认为
  `disjoint`；
- 每个 Trial 都记录 warmup/measured count、rank reference 和 unit-ID hash；
- warmup request、Attempt 和 Session 事实以 `phase=warmup` 持久化；
- 指标投影和质量判定排除 warmup 事实；
- warmup provenance 不保存 prompt、response 正文或 secret。

显式 measured 数量为 `M`、ratio 为 `r` 时：

```text
warmup_count = ceil(M * r)
```

measured 为 `"all"` 时，取满足下式的最大整数 `M`：

```text
M + ceil(M * r) <= eligible_total
```

再令 `warmup_count = ceil(M * r)`。例如 eligible 总数为 1000、ratio 为 10%，则 warmup=91、
measured=909。

### 9.5 默认预热

warmup 默认开启：

- independent workload：`request-count`，count=1，concurrency=1；
- Session workload：`first-turn`，count=1，concurrency=1；
- Sweep：每个 Trial 都分配自己的 1 条、1 并发 warmup；
- 显式 `[warmup] kind = "disabled"` 关闭预热，但仍作为可追溯 `PluginBinding` 记录。

## 10. 输出长度语义

保留现有 Sweep `length_pairs` 的二元组配置形式，但修正其运行语义：

```toml
[trials]
kind = "sweep"
length_pairs = [[512, 128], [2048, 256]]
```

对每个 `[input_tokens, output_tokens]`：

- input tokens 是 prepared-data eligibility/filter 条件；
- output tokens 不参与数据过滤；
- output tokens 覆盖该 Trial 每个请求的 `max_output_tokens`，最终进入协议 `max_tokens`；
- warmup 和 measured 使用同一 Trial 输出覆盖值；
- 如果 Trial 没有配置输出覆盖，保留 prepared request 原有的输出上限；
- 输入 token 条件相同、仅输出覆盖不同的 Trial，可以从同一 eligible 数据集中规划，
  但仍受全 Run warmup/measured 互斥规则约束。

当前实现会同时精确过滤 input/output token pair，需要修正；旧语义不作为兼容模式保留。

## 11. 数据分配顺序

已确认的概念顺序：

```text
prepared workload units
-> 按配置顺序执行 SelectorPlugin 链
-> 根据 selection priority 得到所需候选集合
-> OrdererPlugin 产生唯一确定性最终顺序
-> 先分配 Warmup Unit
-> 再从剩余顺序中分配 Measured Unit
```

例如最终使用 historical order，warmup=100，measured=1000：最终顺序的前 100 条归 warmup，
后续 1000 条归 measured。

分配器负责全局互斥，并校验 Plugin 没有重复、伪造或修改 `unit_id`。数据分配是固定不变式，
不是 Slot。

实现上，Trial Planner 只输出 Trial 描述（例如 `trial_id`、concurrency、length pair 和
模式 metadata），不再输出 `rank_start` / `rank_count`。固定的 Selection Allocator
读取 Trial 描述、最终数量配置、`measured_allocation`、Orderer 结果和 warmup 需求，
统一产生每个 Trial 的 Warmup/Measured allocation reference。

因此当前以下实现责任要从 Sweep/Adaptive Planner 迁入 Selection Allocator：

- reuse/disjoint 分支与 disjoint offset；
- 每个 Trial 的 effective measured count 计算；
- required selection units 和数据充足性证明；
- Warmup Unit 与 Measured Unit 的全 Run 互斥分配；
- allocation rank reference、unit-ID hash 和诊断事实。

`WorkloadFeed` 仍只消费已冻结的 allocation reference，不自行解释
`measured_allocation`。

Adaptive Sweep 不需在 Run 前知道唯一的实际 Trial 序列。Selection Allocator 在任何
网络请求前，根据初始并发点、search method、tolerance、effective measured count
和 warmup 策略，计算最坏搜索路径的数据预算。

有序 eligible relation 预先划分为两个不重叠池：

- warmup 池：容量为最坏路径中所有 Trial warmup 数量之和；
- measured 池：`reuse` 取任一可能 Trial 的最大 measured 数量，`disjoint`
  取最坏路径中所有 Trial measured 数量之和。

Adaptive Trial 实际产生后再从对应池按需领取已冻结 allocation。候选数量无法
满足最坏预算时，在任何请求前失败并给出缺口诊断。最终未走到的路径所预留的
Unit 保持未使用，不转入 measured。

## 12. 与当前实现的对齐程度

已对齐或接近对齐：

- 已有分类 Registry、immutable `PluginBinding` 和冻结 `ComponentGraph`；
- 已有 dataset Reader/Adapter/Transform/Builder 解析；
- Selection 已是磁盘型产物，并保存稳定 manifest；
- 五种 workload mode 已收敛到一个 Trial input 和一个 `LoadEngine`；
- protocol、middleware、response observer、result sink 和 exporter 已有 Registry；
- 内部事件发布已支持固定的在线指标和 SQLite 事实消费者；
- canonical result SQLite 事实和投影已与 export/远端投递分开；
- prepared/selection/feed 路径已有有界内存契约与测试。

主要差距：

- 契约类型和具体实现名尚未统一使用 `Slot` / `Plugin` 后缀；
- Registry category 和 manifest category 仍使用旧名；
- Selector 目前只支持单绑定，并混合了过滤、rank 和最终 count；
- Orderer 目前只有单算法，没有强类型组合排序键；
- warmup 仍是 Trial phase 中的硬编码分支，不是 Slot；
- request warmup 目前复用 Trial prefix，同一数据会再进入 measured；
- first-turn warmup 目前会播种同一 measured Session cohort；
- warmup allocation 目前没有与 measured allocation 做全 Run 互斥；
- reuse/disjoint offset、required selection units 和 `rank_start/rank_count` 目前仍由
  Sweep/Adaptive Planner 计算，尚未收敛到固定 Selection Allocator；
- warmup 目前默认关闭，而新决策是默认 1 条、1 并发；
- length-pair Sweep 目前会同时过滤 input/output metadata，而不是覆盖请求 `max_tokens`；
- 当前 TOML 形状较平，没有一致表达 Slot 与 Plugin 关系；
- Single/Sweep/Adaptive 运行路径已存在，但尚未通过统一的 `TrialPlannerSlot`
  契约装配，且 Adaptive 尚未收敛为 Sweep Plugin 的内部模式；
- 仓库外 Python entry-point discovery 尚未实现，目前不在范围内。

## 13. 必要校验与追溯事实

在发送任何网络请求前，必须证明：

- 所有 Slot cardinality 合法；
- 每个 Plugin 存在且严格配置合法；
- Adapter 输出 capability 被 Protocol 完整接受；
- Builder 与 workload unit capability 匹配；
- Warmup Plugin 支持当前 workload unit kind；
- Selector 的静态上限能满足显式 warmup + measured 需求；
- prepared-data Selector 实际结果能满足每个 Trial 需求；
- Orderer 输出包含唯一 `unit_id` 的确定性全序；
- 不同 Trial 的 Warmup Unit 唯一且不重叠；
- 任何 Warmup Unit 都不存在于任何 Measured Unit allocation；
- measured reuse/disjoint 符合配置；
- output token override 为正整数，并同时应用于 warmup/measured。

Run manifest 和 effective config 必须记录：

- Slot、Plugin name、Plugin version、规范化配置、顺序和 criticality；
- `ComponentGraph` hash；
- 每个 Trial 中每个 Selector 的 before/after count；
- Selector/Orderer 的确定性身份与 seed；
- 每个 Trial 的 warmup/measured count、rank reference 和 unit-ID hash；
- eligible total、required total 和 preflight warning；
- 每个 Trial 的有效 input-token 条件和 output `max_tokens` override；
- warmup/measured phase 事实与失败 diagnostics；
- 相关依赖和 tokenizer fingerprint。

## 14. 测试与交付约束

实现必须拆成多个 tracer-bullet 变更，不得一次做全仓库重写。每个变更都必须在最高稳定
seam 保持或有意更新严格行为测试。

迁移采用“内部小步、对外一次切换”：

- 内部按数据准备、Selection 分配、Trial/warmup、runtime 和结果输出分片实现并补充测试；
- 对外在同一切换点同时启用新 TOML 路径、Slot/Plugin 类型名、Registry category 和 manifest category；
- 不提供双配置解析、旧字段别名、旧 category 别名或自动配置转换；
- 旧配置在 Pydantic 解析阶段失败，并指出已删除字段和建议的新路径；
- 内部临时适配只能存在于开发实现，交付前必须删除，不形成公开兼容层。

最小证据：

- Pydantic 严格配置与精确字段路径错误；
- 多个 Selector Plugin 在临时 SQLite relation 上按顺序组合；
- prepared data 规模增长时 Selection 内存保持有界；
- 相同 source/config/seed/version 下 Selector 与 composite Orderer 结果确定；
- warmup/measured 全 Run 互斥，包括多个 Sweep Trial；
- request-count、request-ratio、first-turn、disabled 和默认 warmup；
- warmup 事实被持久化，但不进入 measured projection；
- length-pair input filtering 与 request max-token override；
- 数据不足时在任何网络请求前失败；
- manifest/effective-config 完整性与深冻结；
- 完整非 E2E 回归、Ruff、compileall、lock check 和 diff check。

修改 result SQLite schema、指标公式、报告语义、依赖、lock 文件、Docker、Helm 或使用外部网络，
仍需按 `AGENTS.md` 单独获得确认。

## 15. 待决策问题

本文档所列设计决策已全部确认，无剩余待决策项。

## 16. 已明确拒绝或延后的方案

- 本次不实现 staircase warmup。
- 不保留旧外部配置兼容。
- 不建立携带 mutable dict 的无类型通用 Hook manager。
- Plugin 不得直接修改 scheduler state。
- canonical SQLite 事实存储不做成可替换 `ResultSinkPlugin`。
- 不公开 `EventSubscriberSlot`；在线指标和 SQLite 事实写入保持固定底盘。
- 不实现仓库外 Python entry-point discovery；仅使用项目内建 Plugin Registry。
- 不增加 dataset source limit；使用有界内存准备完整 source，再执行 Selection。
- Selector Plugin 不得拥有最终 measured 数量。
- 不允许任意多个 Orderer Plugin 按顺序反复重排；需要组合排序时使用一个强类型
  `CompositeOrdererPlugin`。
- Sweep output-token 值不作为数据集过滤条件。
- 不保留 `units_per_trial` 数组和数量线性插值；变量数量改为
  `selection.measured_count_multiplier` 的并发倍数公式。
- 不保留 first-turn warmup 向 measured Session 传递 context 的旧行为。
