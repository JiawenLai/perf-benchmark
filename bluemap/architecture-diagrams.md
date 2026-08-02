# perf-benchmark 架构与运行流程

> 当前实现基线：2026-08-02。本文描述 canonical 代码路径，不包含已退休的旧 CLI、旧 scheduler 或兼容 facade。
> 图中的实线箭头表示调用或数据传递，虚线箭头表示只读查询、异步事实写入或后处理投影。

## 1. 端到端流程图

```mermaid
flowchart TD
    CLI["CLI<br/>console_main / cli.main"] --> CONFIG["EffectiveConfig<br/>严格加载与校验"]
    CONFIG --> GRAPH["ComponentGraph<br/>冻结组件与 Plugin binding"]
    GRAPH --> PREFLIGHT["Model preflight<br/>确认模型与协议能力"]
    GRAPH --> PREPARE["DatasetPipeline.prepare<br/>流式准备数据"]
    PREFLIGHT --> PREPARE

    PREPARE --> PREPARED[("Prepared SQLite<br/>完整规范化数据")]
    PREPARED --> SELECTION[("Frozen Selection<br/>候选、顺序、identity")]
    SELECTION --> ASSEMBLY["Trial assembly<br/>Allocation + SchedulingResolution"]
    ASSEMBLY --> PHASE["TrialPhaseExecutor.execute<br/>warmup / steady / drain / cleanup"]

    PHASE --> FEED["WorkloadFeed<br/>只读 rank window"]
    FEED --> ENGINE["LoadEngine.run_trial<br/>唯一异步调度循环"]
    ENGINE --> PROTOCOL["ProtocolClient.execute<br/>HTTP 编码、流式/非流式解码"]
    PROTOCOL --> TARGET["LLM inference service"]
    TARGET --> PROTOCOL

    ENGINE -. "EventEnvelope" .-> INGEST["PersistedFactIngestion<br/>有界队列批量写入"]
    INGEST --> FACTS[("Result SQLite v4<br/>request / attempt / session / arrival facts")]
    FACTS --> TRIAL_PROJECTION["TrialProjection<br/>重算 summary / quality / metric points"]
    TRIAL_PROJECTION --> RUN_PROJECTION["RunProjection<br/>完成 Run / 创建 outbox"]
    RUN_PROJECTION -.-> REPORT["Console / HTML / CSV / XLSX"]
    RUN_PROJECTION -.-> POST["PostProcessExecutions<br/>export / remote sync"]
```

### 流程说明

1. `perf_benchmark.cli.entrypoint:console_main` 只解析入口参数并转交 canonical CLI，不持有请求、Session 或结果状态。
2. `load_effective_config(...)` 把 TOML、直接参数和 `--set` 覆盖合并为严格的 `EffectiveConfig`。未知字段、非法类型和跨字段冲突必须在运行前失败。
3. `build_component_graph(...)` 在 Run 开始前解析并冻结 reader、adapter、selector、workload、protocol、reporter、exporter 和 result sink。运行期间不能替换 Plugin。
4. `DatasetPipeline.prepare(...)` 逐条或分批读取源数据，原子生成 prepared SQLite；之后创建可复现的 Selection 和 Trial rank allocation。
5. `TrialPhaseExecutor.execute(...)` 是每个 Trial 唯一的阶段入口，固定 warmup、measured、事实摄取、projection 和 cleanup 的先后顺序。
6. `WorkloadFeed` 以只读方式按 rank window 供给数据；`LoadEngine.run_trial(...)` 执行五种 workload 共用的唯一异步调度循环。
7. `ProtocolClient` 隔离 Chat、embedding、rerank、多模态和 audio 的 HTTP 差异，并把流式或非流式响应统一为 `RequestResult`。
8. 运行事件先作为事实写入 SQLite，Trial/Run projection 再从事实计算指标。报告、导出和远端同步不是事实源。

### 主要代码位置

| 阶段 | 主要实现 |
|---|---|
| CLI 与配置 | `perf_benchmark/cli/entrypoint.py`、`perf_benchmark/config/loader.py` |
| 组件冻结 | `perf_benchmark/application/components.py` |
| 数据准备与 Selection | `perf_benchmark/datasets/pipeline/` |
| Trial 装配 | `perf_benchmark/application/trial_assembly.py`、`application/scheduling.py` |
| 阶段执行 | `perf_benchmark/application/phase_execution.py` |
| 调度与协议 | `perf_benchmark/engine/load_engine.py`、`perf_benchmark/protocols/` |
| 事实与投影 | `perf_benchmark/results/ingestion.py`、`projection.py`、`run_projection.py` |
| 报告与后处理 | `perf_benchmark/results/reports.py`、`post_process.py` |

## 2. 分层架构图

```mermaid
flowchart TB
    subgraph ENTRY["入口与配置层"]
        CLI2["cli<br/>命令、参数映射、终端展示"]
        CONFIG2["config<br/>严格模型、覆盖、schema"]
    end

    subgraph COMPOSITION["组合与领域层"]
        APP["application<br/>唯一 composition root"]
        CORE["core<br/>领域模型、事件、状态、枚举"]
    end

    subgraph CAPABILITY["能力模块"]
        DATASETS["datasets<br/>read / normalize / build / select / feed"]
        ENGINE2["engine<br/>schedule / permit / session / drain"]
        PROTOCOLS["protocols<br/>HTTP transport / encode / decode"]
        RESULTS["results<br/>facts / metrics / report / sync"]
    end

    subgraph INFRA["外部基础设施"]
        SOURCES["Dataset sources<br/>JSONL / directory / Arrow / HF"]
        HTTP["Inference HTTP service"]
        SQLITE[("Canonical SQLite")]
        MYSQL[("Optional MySQL projection")]
    end

    CLI2 --> APP
    CONFIG2 --> APP
    APP --> CORE
    APP --> DATASETS
    APP --> ENGINE2
    APP --> PROTOCOLS
    APP --> RESULTS
    DATASETS --> CORE
    ENGINE2 --> CORE
    PROTOCOLS --> CORE
    RESULTS --> CORE
    SOURCES --> DATASETS
    ENGINE2 --> PROTOCOLS
    PROTOCOLS --> HTTP
    DATASETS --> SQLITE
    RESULTS --> SQLITE
    RESULTS -. "outbox / sync" .-> MYSQL
```

### 模块责任

| 模块 | 拥有的责任 | 明确不负责 |
|---|---|---|
| `cli` | 参数、子命令、用户输出 | 数据准备、调度状态、SQL 事实 |
| `config` | 严格配置模型、TOML 加载、覆盖和校验 | 服务请求、运行时默认猜测 |
| `core` | 跨层领域模型、事件、状态机、枚举 | CLI、HTTP、文件、SQLite、报告 |
| `application` | 组件组合、Run/Trial 编排、warmup/sweep、生命周期顺序 | 具体协议解码、具体 SQL schema |
| `datasets` | reader、adapter、recipe、prepared snapshot、Selection、feed | 请求到达调度、HTTP 执行 |
| `engine` | 唯一 Trial loop、Permit、Session、timer、retry、drain、cancellation | payload 解析、报告渲染 |
| `protocols` | HTTP transport、请求编码、流式/非流式响应解析 | Selection、Session 调度、指标聚合 |
| `results` | 事实写入、原子投影、指标、报告、export、remote sync | 反向控制 Engine 或删除本地事实 |

### 依赖规则

- `application` 是唯一 composition root；具体实现不能绕过它在运行期动态注册或替换组件。
- `core` 保持基础设施无关，不导入 CLI、SQLite、HTTP client 或报告模块。
- `engine` 消费冻结的 `TrialInput` 和异步 feed，不重新解析 raw workload 配置。
- `protocols` 只把 `ModelInput` 映射为目标协议并返回统一结果，不修改 scheduling state。
- `results` 从持久化事实构建展示和远端投影，不能反向影响当前 Trial。
- `compat` 只用于旧模块路径或入口兼容，新核心逻辑不得依赖它。

## 3. Trial 运行时序图

```mermaid
sequenceDiagram
    autonumber
    participant CLI as CLI
    participant APP as Application
    participant DATA as DatasetPipeline / Feed
    participant ENGINE as LoadEngine
    participant PROTOCOL as ProtocolClient
    participant TARGET as Inference Service
    participant FACTS as Fact Ingestion / SQLite
    participant PROJECTION as Trial / Run Projection

    CLI->>APP: run_benchmark(EffectiveConfig)
    APP->>APP: build and freeze ComponentGraph
    APP->>DATA: prepare dataset and Selection
    DATA-->>APP: PreparedDatasetRef + SelectionRef
    APP->>APP: prepare_trial_run + resolve scheduling
    APP->>FACTS: begin Run and Trial facts

    opt request warmup or first-turn warmup
        APP->>ENGINE: run warmup with isolated policy
        ENGINE->>DATA: fetch warmup rank window
        DATA-->>ENGINE: bounded WorkloadUnit batch
        ENGINE->>PROTOCOL: execute warmup RequestSpec
        PROTOCOL->>TARGET: HTTP request
        TARGET-->>PROTOCOL: stream or JSON response
        PROTOCOL-->>ENGINE: RequestResult
    end

    APP->>ENGINE: run_trial(frozen TrialInput)
    loop steady phase until feed exhausted or duration boundary
        ENGINE->>DATA: fetch bounded measured units
        DATA-->>ENGINE: WorkloadUnit batch
        ENGINE->>ENGINE: completion -> timer -> input -> Permit
        ENGINE->>PROTOCOL: execute RequestSpec
        PROTOCOL->>TARGET: HTTP request
        TARGET-->>PROTOCOL: chunks / usage / terminal response
        PROTOCOL-->>ENGINE: normalized RequestResult
        ENGINE-->>FACTS: Request / Attempt / Session / Arrival events
    end

    ENGINE->>ENGINE: duration boundary -> drain -> cleanup
    ENGINE-->>APP: TrialSummary + immutable diagnostics
    APP->>FACTS: close bounded ingestion queue
    FACTS-->>APP: all terminal facts committed
    APP->>PROJECTION: project Trial from persisted facts
    PROJECTION->>FACTS: metric_points + diagnostics + completed
    APP->>PROJECTION: complete Run projection
    PROJECTION-->>APP: report / export / outbox ready
```

### 时序说明

1. 数据准备、Selection 和 scheduling resolution 都发生在 Trial 运行前；Engine 不接受尚未冻结的配置。
2. warmup 使用隔离的 policy 实例和 rank window，不把随机状态、Session context 或 measured facts 带入正式阶段。
3. steady phase 中，Feed 只按配置的 unit/byte 上限供给；Engine 的 task、timer、Session 和 context 也分别受上限约束。
4. Engine 每个 tick 的语义顺序是：处理已完成 Attempt、激活到期 timer、填充输入、处理 Permit/dispatch。该顺序保证相同输入和 seed 下可复现。
5. Protocol 层可产生流式 chunks 或一次性 JSON，但 Engine 最终只消费统一 `RequestResult` 和响应事件。
6. duration boundary 后不再创建新 Attempt，只允许已在途请求进入 drain。drain timeout、取消和 invariant failure 共用幂等 cleanup 路径。
7. 事实队列完全关闭并提交后才执行 Trial projection。Projection 在一个 SQLite transaction 内写入指标、diagnostics 和 completed 状态。
8. 所有 Trial 提交后才完成 Run projection；export/sync 是 Run 完成后的独立 Post-process Execution。

## 4. 数据流图

```mermaid
flowchart LR
    subgraph PREPARATION["准备期：可写，失败时清理半成品"]
        SOURCE["Raw source<br/>file / directory / Arrow / HF / synthetic"]
        READER["DatasetReader<br/>只解释物理格式"]
        ADAPTER["Adapter + Transform<br/>规范化为 ModelInput"]
        BUILDER["WorkloadBuilder<br/>request 或 conversation / turn"]
        STAGING[("Staging SQLite")]
        PREPARED2[("Prepared snapshot")]
        SOURCE --> READER --> ADAPTER --> BUILDER --> STAGING --> PREPARED2
    end

    subgraph SELECTION2["选择期：冻结可复现 identity"]
        SELECTOR["Selector<br/>候选范围"]
        ORDERER["Orderer<br/>稳定顺序"]
        SELECTED[("Selection<br/>ranks + selected_ids_hash")]
        ALLOCATION["TrialAllocation<br/>warmup / measured rank window"]
        SELECTOR --> ORDERER --> SELECTED --> ALLOCATION
    end

    subgraph RUNTIME["运行期：只读且内存有界"]
        FEED2["WorkloadFeed<br/>prefetch_units + prefetch_mb"]
        ENGINE3["LoadEngine<br/>Logical Request / Attempt / Session"]
        CLIENT["ProtocolClient"]
        EVENTS["EventEnvelope"]
        FEED2 --> ENGINE3 --> CLIENT --> ENGINE3
        ENGINE3 --> EVENTS
    end

    subgraph RESULT["结果期：先事实，后派生"]
        QUEUE["Bounded ingestion queue"]
        DB[("Result SQLite v4 facts")]
        METRICS[("Versioned metric_points")]
        VIEWS["Console / report / export / remote projection"]
        QUEUE --> DB --> METRICS --> VIEWS
        DB --> VIEWS
    end

    PREPARED2 --> SELECTOR
    ALLOCATION --> FEED2
    EVENTS --> QUEUE
```

### 数据对象与追溯关系

| 对象 | 保存什么 | 为什么独立保存 |
|---|---|---|
| Prepared snapshot | 完整规范化请求、conversation 和 turn | 证明源数据经过怎样的 reader/adapter/builder 处理 |
| Selection | 本次候选、顺序、seed、selector/orderer binding、selected IDs hash | 证明“选中了什么”和“为什么按此顺序” |
| Trial Allocation | 每个 Trial 的 warmup/measured rank window，以及 reuse/disjoint 规则 | 证明某个 Trial 实际消费了 Selection 的哪一段 |
| Runtime facts | Logical Request、Attempt、Arrival、Session、phase 和 diagnostics | 证明运行时发生了什么，区分 demand 与真实执行 |
| Metric points | 从事实计算的带 `formula_version` 指标 | 允许报告复算和公式审计，不用展示值替代原始事实 |
| Post-process Execution | 每次 export/sync 的状态、产物、哈希、错误和重试 | 不覆盖原 Run，也不把远端投递混成 benchmark 请求 |

### 有界内存约束

- Reader、adapter、builder 和 profile 必须逐条或分批处理，不能把全量数据变成 `list`、DataFrame 或 `to_pylist()`。
- Staging/prepared 构建按 rows 和 serialized bytes 双上限 flush。
- `WorkloadFeed` 同时受 `prefetch_units` 与 `prefetch_mb` 限制；SQLite 查询在线程边界执行。
- Engine 的 input/deferred、Attempt task、timer、Session 和 context 都有独立 count/MB 上限。
- 事实写入使用有界 `asyncio.Queue`；报告使用聚合或分批查询，不把全部请求事实读入内存。

## 5. 四组状态变化图

### 5.1 Logical Request 状态

```mermaid
stateDiagram-v2
    [*] --> pending: 创建逻辑需求
    pending --> ready: 进入有界输入缓冲区
    ready --> admission_pending: 请求 policy 决策
    ready --> expired: Trial boundary 已到

    admission_pending --> deferred: DeferRequest(due time)
    admission_pending --> rejected: RejectRequest
    admission_pending --> expired: 越过 Trial boundary
    admission_pending --> admitted: AdmitRequest

    deferred --> ready: due time 到达
    deferred --> expired: Trial boundary 已到

    admitted --> scheduled: 分配 dispatch sequence
    scheduled --> in_flight: 创建并启动 Attempt
    scheduled --> cancelled: 调度后、执行前取消

    in_flight --> streaming: 收到 first output
    in_flight --> succeeded: 非流式成功或无 chunk 成功
    in_flight --> failed: HTTP / protocol / client error
    in_flight --> timed_out: request timeout
    in_flight --> cancelled: cancellation / drain cleanup

    streaming --> succeeded: 响应完成
    streaming --> failed: 流中错误
    streaming --> timed_out: stream timeout
    streaming --> cancelled: cancellation / drain cleanup

    rejected --> [*]
    expired --> [*]
    succeeded --> [*]
    failed --> [*]
    timed_out --> [*]
    cancelled --> [*]
```

说明：

- Logical Request 表示一次 workload 需求；Attempt 表示一次真实协议执行。Retry 复用 `request_id`，但创建新的 `attempt_id`。
- `rejected` 和 `expired` 在创建 Attempt 前终止，因此不能计为 HTTP failure。
- `deferred` 不是终态；到期后重新进入 `ready`，若到期前 Trial boundary 已到则变为 `expired`。
- 终态包括 `rejected`、`expired`、`succeeded`、`failed`、`timed_out` 和 `cancelled`。
- 状态与允许转换定义在 `perf_benchmark/core/runtime.py::RequestLifecycleState` 和 `_REQUEST_TRANSITIONS`。

### 5.2 Run / Trial 状态

```mermaid
stateDiagram-v2
    [*] --> run_running: begin_run
    run_running --> trial_running: begin_trial

    state trial_running {
        [*] --> warmup
        warmup --> steady: warmup 完成或未配置 warmup
        steady --> drain: feed exhausted 或 duration boundary
        drain --> [*]: 在途请求完成或 cleanup 结束
    }

    trial_running --> trial_completed: TrialProjection 单事务成功
    trial_running --> trial_failed: 执行、持久化、投影或 cleanup 失败

    trial_completed --> trial_running: 开始下一个 Trial
    trial_completed --> run_projection: 所有 Trial 已完成
    trial_failed --> run_failed

    run_projection --> run_completed: RunProjection 提交成功
    run_projection --> run_failed: RunProjection 失败

    run_completed --> [*]
    run_failed --> [*]
```

说明：

- `warmup`、`steady`、`drain` 是运行 phase，定义在 `perf_benchmark/core/events.py::RunPhase`。
- warmup 事实不进入 measured 主指标；steady 是正式测量窗口；drain 不再创建新 Attempt。
- Trial 只有在事实完整提交、metric points 与 diagnostics 成功写入后才能标记为 `completed`。Projection 任一步失败都必须回滚。
- Run projection 只在所有 Trial 完成后执行，并按配置创建远端 outbox。
- 失败优先级由阶段执行和持久化语义统一处理，不能把部分结果标记为成功。

### 5.3 Session 状态

```mermaid
stateDiagram-v2
    [*] --> candidate: prepared conversation 可用
    candidate --> ready: 获得 active Session 容量
    candidate --> expired: Trial boundary 前未准入

    ready --> active_turn: dispatch 当前 Turn
    active_turn --> thinking: Turn 成功且存在下一 Turn
    active_turn --> completed: 最后一个 Turn 成功
    active_turn --> failed: Turn 失败且 policy 终止 Session
    active_turn --> cancelled: drain timeout / cancellation

    thinking --> ready: think-time timer 到期
    thinking --> cancelled: drain timeout / cancellation

    completed --> [*]
    failed --> [*]
    expired --> [*]
    cancelled --> [*]
```

说明：

- Session 是有状态 conversation 的 Trial 内执行实例；独立请求不会被伪装成单 Turn Session。
- 同一 Session 内的 Turn 必须严格串行；不同 Session 可在全局容量限制内并发。
- think time 只创建有界 timer，不创建 Permit，也不形成补发流量债务。
- Session runtime、ready/thinking 引用和 context 分别受 active Session、timer 与 context MB 上限约束。
- `completed`、`failed`、`expired` 或 `cancelled` 后必须释放 task、timer、ready 引用和 context，最终 `remaining_*` diagnostics 应为零。

### 5.4 Post-process Execution 状态

```mermaid
stateDiagram-v2
    [*] --> outbox_pending: RunProjection 冻结远端 payload
    [*] --> execution_running: 用户启动 export
    outbox_pending --> execution_running: sync worker 领取 outbox

    execution_running --> execution_completed: 产物原子写入或远端投递成功
    execution_running --> execution_failed: renderer / filesystem / remote sink 失败

    execution_failed --> retry_pending: 保留失败事实，等待显式重试
    retry_pending --> new_execution_running: 创建新的 execution_id
    new_execution_running --> execution_completed: 重试成功
    new_execution_running --> execution_failed: 重试失败

    execution_completed --> [*]
```

说明：

- 每次 export 或 remote sync 都有独立 `execution_id`，实现位于 `perf_benchmark/results/post_process.py`。
- 成功保存 artifact path/hash 或 delivered timestamp；失败保存脱敏错误。
- Retry 创建新的执行历史或推进独立 outbox 尝试，不覆盖原 Run、Trial 或过去的 execution。
- 远端投递成功不会删除 canonical 本地事实；`save_local=false` 场景也必须先确认远端 Run/Trial/execution 已事务性完成。

## 6. 跨图不变量

1. **配置严格**：所有变化在 Run 前解析和冻结，非法值不能延迟到请求热路径才失败。
2. **内存有界**：数据准备、运行 feed、task、timer、Session、context 和事实队列都有 count 或 byte 上限。
3. **运行只读**：prepared snapshot、Selection 和 Trial Allocation 在 runtime 前冻结；Trial 期间只按 rank window 读取。
4. **调度唯一**：五种 workload 共用一个 `LoadEngine.run_trial(...)` loop，不恢复模式专属 runner。
5. **语义可复现**：相同输入、配置、seed、依赖和 tokenizer 指纹产生相同 Selection、policy identity 和稳定顺序。
6. **事实可追溯**：Logical Request、Attempt、Arrival、Session、Trial、Run 和 Post-process Execution 分别持久化。
7. **报告可重算**：SQLite 保存原始事实和 versioned metric points；展示不能替代或删除事实。
8. **异步不阻塞**：文件扫描、SQLite 批量工作和 tokenizer 加载位于准备期或明确线程边界。

## 7. 相关文档

- 当前实现基线：[current-implementation-map.md](current-implementation-map.md)
- 统一 LoadEngine 设计：[unified_load_engine_architecture.md](unified_load_engine_architecture.md)
- 数据采样与调度：[dataset_sampling_scheduling_design.md](dataset_sampling_scheduling_design.md)
- 结果生命周期：[../docs/concepts/result-lifecycle.md](../docs/concepts/result-lifecycle.md)
- 数据处理流程：[../docs/concepts/data-flow.md](../docs/concepts/data-flow.md)
- 调度模型：[../docs/concepts/scheduling-model.md](../docs/concepts/scheduling-model.md)
