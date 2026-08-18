# 性能测试工具设计方案

> 本方案基于当前仓库 `perf-benchmark` 的完整实现与已有蓝图整理。当前代码已经形成稳定的三阶段执行链路，并经过多轮重构、契约测试和验收；文档中的“目标设计”表示在现有健壮实现之上继续强化阶段边界、产物身份和可审计性，不表示当前系统只是概念雏形。两者不一致时，优先通过验收测试和一次性替换完成收敛，不保留长期兼容层。

## 1. 设计目标与边界

### 1.1 目标

本工具用于对大模型服务、AI 网关和兼容 OpenAI/MindIE 等协议的推理服务进行可复现、可观测、低客户端开销的性能测试，重点回答四类问题：

1. 目标服务在不同并发、到达率、会话数和上下文长度下的吞吐、延迟和稳定性如何。
2. 客户端自身是否成为瓶颈，例如 CPU、内存、连接池、事件循环、队列或序列化开销。
3. 某次测试使用了哪些数据、采样顺序、调度策略、协议实现和公式，能否复跑与审计。
4. 测试结果能否脱离原始数据集和在线过程重新计算、重新导出或同步到外部系统。

### 1.2 非目标

- 不把工具做成通用分布式任务编排平台；第一阶段保持模块化单体、单进程执行。
- 不在压测热路径上承载复杂查询、报表生成或 MySQL 同步。
- 不把数据集语义、协议 wire 格式、调度策略混在一起；三者通过强类型模型和 capability 校验连接。
- 不默认保存 prompt、响应正文、API Key 等敏感内容；只保存指标所需的摘要和经脱敏处理的诊断。

### 1.3 设计原则

1. **先冻结、后执行**：配置、插件目录、组件图、Prepared Dataset、Selection、Trial Allocation 在运行前冻结；运行时只消费冻结的 `ExecutionPlan`。
2. **有界内存**：任何数据源、队列、预取、活动会话和 in-flight 请求都必须有显式上限。
3. **事实与投影分离**：SQLite 原始事实是唯一本地事实源；指标、质量结论、报告和同步均从事实投影。
4. **主流程固定、变化点插槽化**：固定阶段不伪装成回调；确有替换或多绑定需求的行为才暴露强类型 Slot。
5. **状态只能由调度器改变**：Policy 只能读取不可变 snapshot 并返回 command；Subscriber 只能观察已发生事实。
6. **可复现优先**：seed、源指纹、算法版本、插件版本、配置 hash 和依赖身份进入 manifest。

## 2. 端到端架构总览

```mermaid
flowchart LR
    A[CLI/YAML] --> B[EffectiveConfig]
    B --> C[Plugin Bootstrap + Freeze]
    C --> D[Workload Preparation]
    D --> E[Immutable Execution Plan]
    E --> F[Load Execution]
    F --> G[(Persisted Run Facts SQLite)]
    G --> H[Result Processing]
    H --> I[(Versioned Result Projection)]
    I --> J[Report/Export/Sync]
    F -. online observation .-> K[Adaptive Coordinator]
    K -. next frozen trial .-> E
```

### 2.1 顶层模块

| 分层 | 当前代码 | 主要职责 | 明确不负责 |
|---|---|---|---|
| 配置 | `perf_benchmark/config` | 严格解析、默认值、跨字段校验、CLI 覆盖 | 调度和网络请求 |
| 核心领域 | `perf_benchmark/core` | `ModelInput`、资源身份、事件、错误、插件元数据 | HTTP、SQLite、报告 |
| 数据集 | `perf_benchmark/datasets` | Reader、Adapter、Workload 构建、Prepared Snapshot、Selection | Trial 调度 |
| 调度引擎 | `perf_benchmark/engine` | Arrival、Permit、Session、Attempt、Clock、状态转换 | 数据格式解析、指标公式 |
| 协议 | `perf_benchmark/protocols` | HTTP 传输、编码、SSE/普通响应解码、流式观测 | 何时发请求、选什么数据 |
| 应用编排 | `perf_benchmark/application` | 唯一 composition root，冻结组件并串接三阶段 | 定义底层事实语义 |
| 结果 | `perf_benchmark/results` | 事实落库、投影、公式、质量、报表、Exporter/Sink | 发起模型请求 |
| CLI/Web | `perf_benchmark/cli`、`application/web_dashboard.py`、`application/ui_host.py` | 参数入口、Web 控制面、运行状态、查询入口、UI 扩展 | 复制核心业务逻辑 |

依赖方向固定为：`cli -> application -> {datasets, engine, protocols, results} -> core`。`core` 不反向依赖应用、协议或存储。

### 2.2 Run 生命周期

```text
BOOTSTRAP -> PREFLIGHT -> PREPARE -> SELECT -> PLAN
          -> WARMUP? -> STEADY -> DRAIN -> COMMIT
          -> POST_PROCESS -> CLOSED
```

三阶段对外契约建议固定为：

```text
WorkloadPreparer.prepare(PreparationIntent) -> ExecutionPlanRef
LoadExecutor.execute(ExecutionPlanRef) -> PersistedRunFactsRef
ResultProcessor.process(PersistedRunFactsRef, ProjectionContract) -> ResultProjectionRef
```

每个阶段自己拥有边界内的阻塞线程、取消、清理、错误翻译和产物发布；上层 Run Coordinator 只负责编排，不解释底层数据。

## 3. 语义范围与核心对象

### 3.1 语义分层

```text
物理数据 format
  -> RecordAdapter 语义
  -> ModelInput capability
  -> WorkloadUnit / Session
  -> Trial Allocation
  -> Logical Request
  -> Attempt
  -> Result Fact / Metric Projection
```

- `format` 表示 JSON、JSONL、CSV、Parquet、Arrow、目录或 HuggingFace streaming 等物理载体。
- `adapter` 表示 OpenQA、ShareGPT、Alpaca、`openai-messages`、embedding、rerank、audio 等记录语义。
- `ModelInput` 表示 chat、completion、embedding、rerank、audio 及 multimodal 输入能力。
- `protocol` 只负责线上 wire contract，如 `/v1/chat/completions`、`/v1/responses`、SSE 或非流式响应。
- `WorkloadUnit` 是可分配的最小负载单元：独立请求或完整会话；会话不能被选择器切成半个 session。
- `Logical Request` 表示一次业务请求；一次 Logical Request 可因瞬时失败产生多个 `Attempt`，重试不增加逻辑请求数量。

### 3.2 请求和会话状态

```text
PENDING -> READY -> ADMISSION_PENDING
                    |-> REJECTED
                    |-> DEFERRED -> READY
                    |            `-> EXPIRED
                    `-> ADMITTED -> SCHEDULED -> IN_FLIGHT -> STREAMING
                                                        |-> SUCCEEDED
                                                        |-> FAILED
                                                        |-> TIMED_OUT
                                                        `-> CANCELLED
```

会话额外维护当前 turn、context 模式、think time、活动 Attempt 和终止原因。一个 Session 同一时刻最多有一个执行中的 Turn；跨 Session 可以并发。

### 3.3 三类时间

1. **Wall/monotonic 调度时间**：用于到达、超时、drain 和 think time，运行时只使用 monotonic clock。
2. **目标服务时间**：请求发送、首 token、末 token、连接和解码时间，用于性能指标。
3. **历史时间**：数据中的历史开始时间或 replay offset，只在准备期保存，运行时映射为 due time，不在数据层 sleep。

## 4. Workload Preparation / 负载准备

负载准备的输出不是“加载好的 Python 列表”，而是带身份、版本和边界信息的不可变执行计划。当前实现入口为 `application/workload_preparer.py`，数据落盘使用 Parquet/Arrow/SQLite 工作存储，后续设计是在已有能力上进一步把 Prepared Dataset、Selection 和 Prepared Workload 的边界表达得更严格。

### 4.1 准备阶段输入输出

**输入 `PreparationIntent`**：

- 严格解析后的 `EffectiveConfig`；
- Dataset source、format、adapter、workload view；
- selector/orderer 或目标 Selection Policy；
- trial 点、warmup、repetition、Candidate Demand；
- tokenizer/media 配置、全局 seed、运行目录和缓存策略；
- 已冻结的 Preparation Slot 绑定。

**输出 `ExecutionPlanRef`**：

- `PreparedDatasetRef`：完整 canonical records、候选索引、统计、依赖身份；
- `SelectionRef`：选中集合、顺序、策略 identity、warmup/measured 分配；
- `PreparedWorkloadRef`：请求/会话物化产物、rank window、media reference；
- `TrialPlan`：调度类型、上限、持续时间、drain、重复试验身份；
- `ComponentGraph`、effective config hash、资源指纹和 manifest。

任何部分产物未原子发布时，不返回成功的引用；失败时清理 staging 目录并记录脱敏诊断。

### 4.2 小模块设计

#### 4.2.1 Source Reader

职责是有界读取原始记录，不理解业务语义。

- JSON 使用流式解析，JSONL/CSV 逐行读取，Parquet/Arrow 使用 batch cursor；目录先建立外存文件索引，再按稳定排序逐条消费。
- HuggingFace 作为可选远程 Source Plugin，必须固定 `revision` 并使用 streaming；不能用它替代普通本地文件读取。
- Reader 输出 `RawRecord(source_id, source_rank, payload, source_metadata)`，不允许隐式 shuffle。

选型结论：保留 `ijson`、`orjson`、PyArrow；Parquet/Arrow 适合列式批处理和跨进程读取，DuckDB 只用于准备期查询、排序和临时 spill，不作为持久化事实库。

#### 4.2.2 Record Adapter

把 `RawRecord` 归一化为 typed `ModelInput`，并声明 `input_kinds`、`unit_kinds` capability。推荐统一 `openai-messages` 作为 chat/multimodal canonical 语义；不同协议的差异留给 Protocol Client。

必须在准备期完成：字段校验、缺失值处理、媒体 locator 记录、历史时间解析、拒绝计数和错误原因分类。不能等到发送请求时才发现 adapter 与 protocol 不兼容。

#### 4.2.3 Workload Builder

- `IndependentRequestBuilder`：一条 normalized input 生成一个独立 unit。
- `ConversationTraceBuilder`：按 group key、稳定排序和 idle-gap 切分完整会话，保证 turn ordinal 连续。
- 会话 workload 计数单位是 session；请求 workload 计数单位是 request。
- context 默认使用 `RecordedContext`；只有显式配置才追加真实输出 `AppendActualOutput`。
- think time 不隐式猜测，必须是 `zero`、`fixed`、`distribution` 或 recorded-completion-gap 等显式策略。

#### 4.2.4 Prepared Dataset

当前 `PreparedDatasetStore` 已能把规范化数据、workload units/turns、population counts 和验证信息落盘。目标结构建议拆为：

```text
Prepared Dataset
  ├─ canonical_records
  ├─ workload_candidates
  ├─ candidate_token_index (按需)
  ├─ media_locators
  └─ manifest / validation journal
```

所有记录先完成全范围语义校验；不能因为最终只选 1000 条就跳过未选记录的结构错误。token index 只在 token-based selection 或报告要求精确 token 时创建，并带 tokenizer identity。

#### 4.2.5 Selection 与 Order

当前是 `Selector + Orderer`；目标逐步收口为接收结构化 `SelectionDemand` 的 Selection Policy，但语义保持不变：

- Selector 决定集合：`first`、`historical-earliest`、`random-without-replacement`、长度分层等；
- Orderer 决定供给顺序：`preserve`、`historical-start-time`、`random`；
- orderer 不能改变 session 内部 turn 顺序；
- 选择前计算总 demand：`warmup + measured × repetitions × trial points`，避免 selection limit 与 measured count 重复配置；
- 对不足、耗尽策略（fail/cycle/reuse）在准备期明确失败或记录。

选择结果必须保存 selected IDs hash、rank、policy config、seed、算法版本和候选统计。

#### 4.2.6 Trial Allocation

Allocation 在 materialization 前完成：

- Point：不同 concurrency/request-rate 点；
- Repetition：重复试验；
- Phase：warmup 与 measured；
- 默认建议 Point `reuse`、Repetition `disjoint`、耗尽 `cycle`，但必须写入 manifest；
- session workload 以 session rank 分配，不能把一个 session 的 turn 分散到不同 Trial。

#### 4.2.7 Prepared Workload 与 Feed

Prepared Workload 是 Selection 之后、执行之前的最终请求就绪 artifact。它只包含被选数据的请求/会话物化结果、媒体引用和 rank metadata；`WorkloadFeed` 只打开该 artifact 和分配的 rank window，不再回读原始数据集或 Selection payload。

Feed 要求：`max_units`、`max_bytes`、prefetch queue、cursor 和 backpressure 全部有界；feed 诊断包含短缺、跳过、解码失败和 supply exhausted。

### 4.3 准备期校验与身份

准备期必须完成以下 fail-fast 校验：

1. adapter 输出 kind 是 protocol 接受 kind 的子集；
2. session、turn、历史 timestamp、媒体 locator 等结构完整；
3. Candidate Demand 可由 selection pool 满足；
4. tokenizer、媒体、数据源 revision、插件版本和配置 hash 可解析；
5. 产物 metadata 与实际文件内容 hash 一致。

准备产物采用 staging + fsync + atomic rename 发布，缓存命中必须验证完整 identity，不猜测“看起来相同”。

## 5. Load Execution / 负载执行

负载执行的核心原则是：所有 workload 类型进入同一个 `LoadEngine.run_trial()` 主循环，差异由 typed policy、arrival、admission、session options 和 limits 表达，不恢复模式专属 runner。

### 5.1 执行组件

#### 5.1.1 TrialPhaseExecutor

当前 `application/phase_execution.py` 负责 warmup、steady、drain、事实 ingestion 和资源观测的阶段连接。目标是把它收敛为薄适配器：

```text
ExecutionPlan -> TrialInput -> LoadEngine -> Persisted Run Facts
```

它不计算最终报告，不从在线摘要推导正式质量结论。

#### 5.1.2 LoadEngine

`LoadEngine.run_trial()` 负责：

- 从 Feed 获取候选；
- 根据 arrival due time、permit 和 admission command 决定何时进入 Attempt；
- 创建/推进 Session；
- 调用 Protocol Client 执行 wire request；
- 处理流式 chunk、首输出、超时、取消和重试；
- 在 terminal 状态后发布 immutable events；
- 等待事实写入成功，再提交 Trial 完成。

completion 优先于 timer、permit 和 input；任何请求结束时必须先清理其引用、timer 和 session 占用，再补充新的候选。

#### 5.1.3 Arrival Policy

- **Closed-loop/fixed concurrency**：完成一个逻辑请求后补充一个 permit，稳定控制 active requests。
- **Open-loop/request rate**：按 deterministic、Poisson 等 arrival 生成 due time，支持 burstiness 和 max in-flight safety cap。
- **Historical replay**：读取准备期保存的历史 start time/offset，按 `time_scale` 投影到 monotonic 时钟。
- **Session arrival**：单独控制新会话到达与 ready turn 选择，不能把“请求 RPS”误当成“新用户 RPS”。

不建议在一个策略中同时隐含固定并发和无限 RPS；`unlimited` 只能在完整 Trial Allocation 提供有限候选时成立。

#### 5.1.4 Admission / Ready Selection / Think Time

Policy 只读取 immutable `RuntimeSnapshot`，返回 typed command：

```text
AdmitRequest | DeferRequest | RejectRequest | RetryAttempt
StopTrial | AbortRun
```

调度器负责校验 command 的 invariant 并 apply。session ready turn 使用 round-robin、weighted-ready-vs-new 或显式 session admission；think time 通过 fake clock 可测试，禁止 `asyncio.sleep` 散落在状态机中。

#### 5.1.5 Protocol Client 与 Middleware

Protocol Client 实现 HTTP transport、请求编码、响应解码和流式时序；不决定 workload 选择或发送时机。当前依赖 `aiohttp`，支持 OpenAI chat/completions、embeddings、rerank、audio 及 SSE/非流式路径；新增 Responses、Anthropic messages 或完整视频能力时增加 protocol slot，不增加 dataset adapter。

Middleware 只包装一次 Attempt，例如鉴权头、请求标记、限流观测和 tracing；不得改变 Logical Request identity。Response Observer 只观测 first-output、chunk、token timing、usage 和错误，不写 scheduler state。

#### 5.1.6 Event 与 Fact Ingestion

事件顺序是“command apply / I/O 完成 -> immutable event -> critical subscriber”。`PersistedFactIngestion` 是 critical subscriber，写入失败时 Trial 不能成功，即使目标已经返回结果。在线 reducer 只用于进度和 adaptive hint，不是正式结果权威来源。

### 5.2 五类公开负载语义

| 类型 | 关键配置 | 语义边界 |
|---|---|---|
| closed-loop | `concurrencies` | 以完成驱动补充，适合固定并发扫点 |
| open-loop | `request_rate`、arrival、duration | 以时间驱动到达，in-flight 是保护上限 |
| historical | historical starts、`time_scale` | 回放历史到达间隔，不重建历史服务端状态 |
| fixed-active-sessions | active sessions、max turns | 控制并行用户数，一个 session 同时一个 turn |
| session-request-rate | request rate、new-session admission、think time | 同时定义新会话与 ready turn 的竞争关系 |

`concurrencies` 是所有 Trial 的最大 in-flight request authority；一元素表示单点，多元素表示按声明顺序的 sweep。不能由某个 plugin 在运行中偷偷改变。

### 5.3 Warmup、Measured、Drain

- Warmup 请求消除连接、模型缓存和客户端冷启动影响，不进入正式性能窗口；warmup candidate 与 measured candidate 不重叠。
- Measured 窗口只在达到 steady 条件后开始，记录 `measured_start_ns/end_ns`。
- Drain 等待已接受请求结束或达到 drain timeout；超时的请求以明确 terminal reason 落事实。
- 每个 phase 都使用同一 LoadEngine，只替换 phase-specific `TrialInput` 和 rank window。

### 5.4 资源边界

需要同时限制：feed prefetch units/bytes、active sessions、max in-flight attempts、event queue、response buffer、timer references、session references、SQLite batch 和 blocking worker 数量。所有阻塞 I/O 通过 bounded worker 或批处理执行，不能阻塞 event loop。

## 6. Result Processing / 结果处理

结果处理分为“事实接收”和“正式投影”两层，二者均不回读原始数据集。

### 6.1 Persisted Run Facts

当前结果 schema v5 的核心事实包括：

```text
runs -> trials -> logical_requests -> request_results (Attempt)
                   |              -> session_results
                   |              -> arrival_facts
                   -> metric_samples / metric_points / diagnostics
```

事实至少包含 run/trial/request/session identity、调度 execution、attempt 状态、发送/首输出/完成时间、token usage、重试关系、错误类别、warmup/measured bounds、selection identity 和 component manifest。请求正文和响应正文默认不持久化。

### 6.2 Result Projection

`ResultProjector` 接收 `PersistedRunFactsRef + ProjectionContract`，生成不可变 `ResultProjectionRef`。Projection identity 由 facts identity、contract version、formula identity、scope 和 delivery kinds 组成；同一事实可以存在多个公式版本和多个 scope 的投影。

正式处理流程：

1. 验证事实库存在且 Trial/Run 已达到完整性要求；
2. 按版本化 metric catalog 计算 request、session、trial、run 指标；
3. 计算质量门禁、SLO、hard failure 和 trial qualification；
4. 写入独立 projection SQLite，校验 content identity 后原子发布；
5. 生成 Reporter/Exporter/Sink 的 post-process execution；失败可重试，不改写事实。

### 6.3 指标域

- **延迟**：TTFT、端到端延迟、每 token 时间、调度等待、连接和解码耗时；
- **吞吐**：请求吞吐、输入/输出 token 吞吐、session/turn 吞吐；
- **并发与到达**：实际 in-flight、active sessions、arrival lag、permit 饥饿；
- **稳定性**：成功率、超时率、重试次数、服务错误、客户端错误；
- **资源**：客户端 CPU、RSS、event-loop lag、队列峰值、连接池健康；
- **质量**：SLO、trial qualified、hard failure、数据/供给短缺。

所有指标必须保存公式版本、窗口、统计量（value/mean/p50/p95/p99 等）和输入事实范围。报告不能从控制台摘要反推。

### 6.4 输出与同步

- HTML/CSV/XLSX Reporter 从 projection 查询模型读取；当前 XLSX 使用 `openpyxl`，HTML 使用内置模板。
- MySQL 是 post-run sink，通过 outbox 和 `PostProcessExecution` 异步/可重试同步，不进入 HTTP 热路径。
- 输出失败不改变已经完成的 Run、Trial 或 Projection 状态；只能把对应 delivery execution 标记为 failed。
- 删除敏感的 preparation artifact 后，仍应能完成 re-projection 和 export。

### 6.5 Web 控制面与 UI 扩展

Web 不是未实现能力，而是已经存在的独立控制面。当前实现由 `web_dashboard.py`、`run_control.py`、`run_service.py`、`worker.py` 和 `web_assets/` 组成：

- `WebRunManager` 管理 Web 创建的 Run、状态文件、数据库和导出目录；
- `RunWorkerSupervisor` 将每个 Run 放入独立 worker 进程，隔离 Web 进程与压测进程，支持启动、等待、取消、崩溃识别和 worker descriptor 恢复；
- `RunControlService` 负责 queued/running/completed/failed/cancelled/tool-crashed/target-failed/configuration-failed 状态，以及资源 lease；
- `create_web_app()` 提供 catalog、Run 创建/列表/详情/取消、SSE 状态流、baseline 分析、HTML/CSV/XLSX 导出和安全下载接口；
- Web 读取 SQLite facts/projection，不直接操作 LoadEngine 的运行时状态；SSE 当前以有界快照轮询方式推送，终态后关闭连接。

因此 Web 的边界是“控制面和展示面”，不是第二套执行引擎。CLI、Web 和未来其他入口都应调用同一个 Run Service/Run Control 边界。

`ui_host.py` 已实现 UI Plugin 的安全扩展契约：

- `UIPluginRegistry` 注册并 allowlist UI plugin，冻结后才能 mount；
- `UIHostApi` 只允许 `route`、`panel`、`chart`、`table_column`、`command` 五类 typed contribution；
- UI plugin 只能使用打包或本地资源，禁止远程脚本、远程 URL 和直接拿数据库/核心插件对象；
- UI plugin 的 manifest 包含 runtime、version、provides 等身份信息。

当前 UI Plugin 是“贡献式扩展”，不是任意替换整个前端，也不是后端 Slot。它的 mount 生命周期、allowlist 和本地资源安全约束已经实现，但 Web catalog、前端页面和 UI Plugin roster 还需要进一步统一，才能让外部 UI plugin 通过 Web API 被发现和展示。

### 6.6 监控、遥测与诊断

监控能力已经分成三条边界，不能混为一个“监控插件”：

#### A. 运行时在线观测（已接入执行链路）

- `OnlineMetricsReducer`：请求/Attempt/Session、permit、arrival、吞吐等运行中摘要，用于进度和 adaptive hint；
- `LoadEngine` 的 event-loop lag probe、dispatch lag、timer/session 引用和 buffered units 统计；
- `MeasuredResourceObserver`：在 measured phase 采集 FD baseline/final/peak；
- `client_health.evaluate()`：按 `client_health_v1` 将 event-loop lag、CPU、RSS、结果队列、FD、connector wait、feed starvation 等与阈值比较；
- `process_metrics.py`：记录进程 RSS high-water mark；`cgroup_resource_limits()` 读取容器 CPU/内存限制。

这些观测属于核心执行的诊断输入，但不替代正式 Result Projection。在线摘要可以用于 UI 进度和自适应提示，正式质量结论必须从持久化事实重新计算。

#### B. Server Diagnostics Plugin（已插件化并进入 ComponentGraph）

`application/server_diagnostics.py` 提供 `server-diagnostics` Registry，当前内建 `prometheus-counters`：

- preflight probe 检查目标 Prometheus endpoint、内容类型、解析器版本和 metric names；
- measured phase 前后采集 bounded snapshot，并计算 counter delta；
- 支持不可用时 `best-effort` 或显式失败策略；
- 结果写入 trial diagnostics，并进入 manifest/provenance。

该类 Plugin 可以扩展为目标服务健康接口、GPU exporter、网关队列指标等，但必须保持“采样/诊断，不改变调度状态”的边界。

#### C. Telemetry Collector/Sink（已实现基础设施，主运行图仍需补齐装配）

`application/telemetry.py` 已实现：

- `TelemetryCollector`：独立采样任务、bounded queue、downsample、drop/error 统计和关闭；
- `SystemTelemetrySampler`：RSS、load、内存、网络、CPU、GPU 等主机指标；
- `PrometheusTelemetrySink`：bounded latest-value exposition；
- `TELEMETRY_COLLECTORS` 和 `TELEMETRY_SINKS` 两个分类 Registry。

这说明遥测的 Slot+Plugin 基础已经存在，但从当前代码检索看，它还没有像 protocol、middleware、response-observer、server-diagnostics、reporter/exporter 一样完整纳入每次 Run 的 `ComponentGraph` 和 measured phase 装配。因此应明确标记为“已实现可复用模块，运行时装配尚需收口”，不能写成完全没有实现，也不能宣称已经是默认 Run 监控链路。

#### D. Profiler Plugin（已实现独立插件边界）

`application/profiler.py` 提供 `profiler` Registry 和 `nsight` subprocess adapter，负责 capability probe、采集窗口、artifact 元数据、stdout/stderr 截断和 provenance。Profiler 是高开销、按需启用的诊断插件，不应默认进入每个 Trial，也不应阻塞 measured request path。

## 7. 调度设计详述

### 7.1 调度对象与不变量

调度器维护 immutable input plan、mutable runtime state 和 append-only facts 三类对象。核心不变量包括：

1. 一个 Logical Request 最多一个 active Attempt；
2. 未 Admit 的请求不能创建 Attempt；
3. 一个 Session 同时最多一个 Turn Attempt；
4. active requests、active sessions、buffered units、timers 不超过 limits；
5. completion 处理优先于新 arrival 和 permit 补充；
6. Trial 结束前所有 critical fact 写入必须成功；
7. seed、trial identity 和 policy version 决定随机序列，不能被任务完成顺序改变。

### 7.2 为什么不采用多 Runner

固定并发、request-rate、历史回放和会话模式如果各维护一套 runner，很快会出现 retry、timeout、drain、指标和持久化语义漂移。统一 `LoadEngine` 让差异集中在 arrival/admission/ready/context/error policy，减少路径数量并能用同一套 contract tests 验证。

### 7.3 自适应调度

自适应 SLO 搜索可以在 Trial 边界读取正式 Trial Projection，选择下一个未执行 concurrency point。它不能读取 Online Observation 作为正式判定，也不能修改当前冻结 Trial 的 scheduler policy。每个新 Trial 重新生成明确的 Allocation、rank window 和 identity。

## 8. Slot + Plugin 设计

### 8.1 Slot 分类

| 阶段 | Slot | 绑定数 | 允许行为 |
|---|---|---:|---|
| 读取 | `DatasetReader` | 1 | 有界输出 `RawRecord` |
| 语义 | `RecordAdapter` | 1 | 输出 typed `ModelInput` |
| 构建 | `WorkloadBuilder` | 1 | 构建 request/session unit |
| 选择 | `Selector` / `Orderer` 或目标 Selection Policy | 1 | 集合与顺序决策 |
| 调度 | `WorkloadController` 及 policy slots | 1 | 读取 snapshot，返回 command |
| 请求 | `ProtocolClient` | 1 | wire encode/decode |
| 请求前 | `RequestMiddleware` | 0..N | 包装 attempt |
| 请求中 | `ResponseObserver` | 0..N | 观测流式时序 |
| 事实 | `EventSubscriber` | 0..N | 指标、进度、事实写入 |
| 运行后 | `ResultSink` / `Reporter` / `Exporter` | 0..N | 同步、展示、导出 |
| 服务诊断 | `ServerDiagnostics` | 0..N | 目标端点 probe、bounded snapshot、delta |
| 遥测采集 | `TelemetryCollector` | 0..N | 进程/主机/容器指标采样 |
| 遥测输出 | `TelemetrySink` | 0..N | Prometheus 或其他监控后端 |
| 性能剖析 | `Profiler` | 0..N | 按需启动外部 profiler 并保存证据 |
| Web UI | `UIContribution` | 0..N | route、panel、chart、table column、command |

### 8.2 Plugin Registry 与 ComponentGraph

当前 `core/plugins.py` 提供 `PluginManifest`、`PluginSpec`、`PluginBinding`、分类 `PluginRegistry`；`application/components.py` 提供 Slot cardinality、严格 config model、`ComponentGraph` 和 manifest hash。

启动顺序固定为：

```text
load_builtin_plugins()
-> （未来需要时）allowlisted entry points discovery
-> freeze registries
-> resolve configured names
-> validate capabilities/config/cardinality
-> build Run-scoped instances
-> freeze ComponentGraph
```

插件必须包含 name、version、capabilities、config schema、source/content digest、权限声明（如适用）。运行中禁止新增、覆盖、重排或热替换插件。

### 8.3 插件边界

- Plugin 不拥有主流程；只能通过构造接口或 typed hook 参与。
- 改变核心状态的 policy 只能返回 command；不能直接操作 queue、session map、permit 或 timer。
- Subscriber 只能消费已 apply 的 immutable event，不能反向驱动核心状态。
- Repository 是唯一事实语义，不作为多个存储插件竞争写入；额外系统只能作为 Sink/Exporter。
- 不建设 `HookManager.emit(stage: str, mutable_context: dict)` 这样的通用弱类型框架。

### 8.4 示例契约

```python
@reader_plugin("jsonl", version="1")
def build_jsonl_reader(intent: DatasetIntent) -> DatasetReader: ...

@adapter_plugin(
    "openai-messages", version="1",
    input_kinds=("chat",), unit_kinds=("independent", "session"),
)
def build_messages_adapter(intent: DatasetIntent) -> RecordAdapter: ...
```

插件 factory 返回运行期实例；实例生命周期属于 Run/Trial，关闭动作由 composition root 或 ComponentGraph 统一管理。插件配置使用 `pydantic` 严格模型，额外字段直接失败。

## 9. 调研、选型与面临的问题

### 9.1 已选技术

| 领域 | 选择 | 原因 |
|---|---|---|
| 异步 HTTP | `aiohttp` | 成熟、流式响应和连接池能力完整，适合 Python event loop |
| 列式准备 | PyArrow Parquet/Arrow | 可分批、可跨进程、适合大数据和稳定 schema |
| 外存查询 | DuckDB | 准备期排序、聚合、spill 简洁；不承担事实持久化 |
| 本地事实 | SQLite | 零外部服务、事务强、便于单机交付和离线投影 |
| 配置 | Pydantic v2 + YAML | 严格类型、跨字段校验、可序列化 manifest |
| 序列化 | `orjson` / `ijson` | 高吞吐 JSON 编解码与流式读取 |
| Tokenizer | transformers/tiktoken（可选） | 覆盖模型 tokenizer，且通过资源 identity 固定版本 |
| 报表 | openpyxl + HTML 模板 | 满足 XLSX 与浏览器交付，无需将报表逻辑塞进执行热路径 |
| 远端同步 | MySQL outbox（可选） | 失败可重试，与本地事实解耦 |

### 9.2 关键待决问题

1. **Prepared Dataset schema 演进**：目标中 canonical records 与 selected workload 仍需进一步拆分；旧缓存直接失效，不做兼容迁移。
2. **外部插件 discovery**：当前内建插件显式 bootstrap 已足够；只有出现真实仓库外插件需求才启用 allowlisted entry points。
3. **媒体生命周期**：准备期只保存 locator，选中后再物化 reference；需定义下载超时、缓存身份和脱敏策略。
4. **会话语义**：记录上下文与追加真实输出对 KV cache 压力不同，必须显式配置并进入报告。
5. **历史回放真实性**：只能复现客户端到达节奏，不能声称复现原服务端排队和 KV 状态；报告中要明确边界。
6. **指标与公式版本**：公式变化必须生成新 formula identity，旧 projection 保持可读，不覆盖历史结果。
7. **客户端资源观测**：RSS、CPU 和 event-loop lag 的采样开销可能扰动短 Trial，需要采样周期、observer 开关和误差说明。
8. **故障注入**：重试、服务 5xx、连接失败、SSE 截断、超时和取消必须区分；不把所有异常压成一个 failed。
9. **分布式扩展**：若未来引入多 worker，应先定义 Run/Trial/Fact identity 和 shard allocation，再考虑消息系统；当前不提前引入 Kafka/Redis。

## 10. 实施顺序与验收门禁

### 10.1 推荐实施顺序

1. 固化三阶段 reference/outcome/status 模型和 payload-free diagnostics。
2. 完成 Prepared Dataset candidate schema、Workload Construction 和完整校验。
3. 将 Selection Demand/Allocation 前移到 materialization 之前，淘汰重复数量配置。
4. 增加 Candidate Token Index、selected-only media materialization 和 Prepared Workload artifact。
5. 让 Feed 只读 Prepared Workload；保持现有 `LoadEngine` 主循环。
6. 抽取 `WorkloadPreparer`、`LoadExecutor`、`ResultProcessor` 异步边界，内部继续使用 bounded blocking worker。
7. 增加 Projection Execution/Result Projection identity，并让 adaptive/post-process 依赖 projection reference。
8. 删除最终 caller 后的旧 builder、旧 selection seam、旧 report facade 和过时缓存 schema。

### 10.2 必须通过的测试

- 大数据集准备 RSS 不随总记录数线性增长；
- 选 1000 条时只物化选中请求和媒体，但未选记录仍完成语义校验；
- session selection 不返回 partial session，计数按 session；
- warmup/measured demand 不足在发送请求前失败；
- 两个 Trial 共享一个 Prepared Workload，只读取不同 rank window；
- Feed 不打开源数据集和 Selection payload；
- adapter/protocol capability 不匹配在准备期失败；
- retry 不增加 Logical Request 数，Attempt identity 可追踪；
- fact ingestion 失败阻止 Trial 成功；
- adaptive 只消费正式 Trial Projection，不消费 Online Observation；
- 两个 formula version 可并存并重现各自报告；
- 导出/同步失败不改变 Run/Projection 完成状态；
- 删除敏感准备产物后仍可 re-project/export；
- completion 优先、timer/permit/session 引用最终归零；
- 随机种子、插件 manifest 和 source fingerprint 相同则准备与调度顺序一致。

## 11. 结论

该工具应被实现为“冻结执行计划 + 统一负载引擎 + 事实驱动结果处理”的模块化单体。负载准备解决数据语义、可复现选择、会话构建和有界物化；负载执行解决 arrival、admission、session、Attempt、协议和资源约束；结果处理解决事实持久化、版本化指标、质量门禁和可重试交付。Slot+Plugin 只暴露真实变化点，并通过分类 Registry、严格配置和不可变 ComponentGraph 管理生命周期，避免形成弱类型、可变、不可审计的通用 Hook 框架。
