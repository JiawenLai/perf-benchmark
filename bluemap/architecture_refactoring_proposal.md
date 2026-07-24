# perf-benchmark 架构重构方案

> 本文档是总体架构背景。可直接实施的固定决策、接口、迁移顺序和代码量门禁以 `bluemap/implementation_blueprint.md` 为准。

## 1. 结论先行

建议将项目重构为一个 **模块化单体（modular monolith）**，核心是一个与 CLI、HTTP、SQLite、Excel 都解耦的基准测试引擎。引擎使用三类可组合策略：

1. **数据策略**：把不同原始数据集归一化为独立请求或会话 Trace。
2. **负载策略**：决定什么时候、允许哪个请求进入执行。
3. **协议策略**：把标准请求编码为 OpenAI/vLLM/SGLang/MindIE 等协议，并把响应解码为统一事件。

运行时数据通过统一的 `BenchmarkEvent` 事件流同时供给进度展示、实时统计和原始事件持久化。报告、Excel、HTML、MySQL 不参与请求执行，而是在一次 Run 完成后从结果仓库读取数据。

数据分组/排序、采样、会话准入、发送节拍与 hook/plugin 的详细边界见 `bluemap/dataset_sampling_scheduling_design.md`。

这个设计可以直接支撑《LLM 多轮对话真实流量回放性能测试方案》中的两种新负载模型：

- 闭环固定活跃会话数。
- 全局开环固定 RPS，但会话内仍严格串行。

## 2. 当前架构的核心问题

当前项目已经有 `config`、`data_loader`、`request_func`、`runner`、`stats` 和 `export` 目录，问题不是“没有分目录”，而是目录之间的职责和依赖方向没有稳定下来。

### 2.1 Runner 是过大的流程对象

`benchmark/runner/dynamic.py` 中的 `DynamicRunner` 同时负责：

- Sweep 参数对齐与数据偏移。
- 数据采样、预热排除和数据耗尽检查。
- static/dynamic/cycle/per-user replay 的模式分流。
- SLA/ACC 自动搜索。
- 执行 async benchmark。
- CSV/SQLite/Excel/分布 HTML 输出。

这些不属于同一个变化原因。新增一种负载模式或存储格式都会修改 Runner。

`Runner.__init__` 还会立即创建存储器和请求引擎，并执行预热网络请求。构造对象应该没有这类外部副作用；预热应该是 `RunTrial` 中一个显式 phase，并能在事件和持久化数据中与 steady phase 区分。

### 2.2 Executor 同时是调度器、HTTP 引擎、统计器和 DAO

`benchmark/runner/executor/benchmark.py` 中的 `ModelBenchmark` 同时：

- 调用 `get_request` 生成请求到达节拍。
- 创建 aiohttp session、semaphore 和 task。
- 调用协议请求函数。
- 把结果 feed 给 `MetricsAccumulator`。
- 更新 tqdm。
- 直接创建 SQLite 表并批量写入。
- 打印指标并序列化 summary row。

因此无法单独测试“调度是否正确”，也无法在不连接 HTTP 和 SQLite 的情况下重放一段事件来校验统计结果。

### 2.3 `request_func` 混合了请求编码、传输和响应解析

`benchmark/request_func/openai_chat.py` 在一个函数中完成 payload 组装、header 组装、HTTP POST、SSE chunk 解析、TTFT/ITL 计时和异常转换。后果是：

- 各协议重复计时和错误处理。
- 无法用离线 chunk fixture 单测响应解析器。
- 不能独立替换 aiohttp，也不易加入网关级计时或 trace header。

### 2.4 数据集输出类型受 benchmark mode 影响

`DatasetConfig.benchmark_mode` 被传入数据加载层，`openai-messages` 根据 dynamic/multi-turn 返回不同结构。这使数据适配器知道了执行模式，实际上两者应通过统一领域模型解耦。

`SampleRequest.prompt` 可以是 `str | dict | list[dict] | list[str]`，同时承载协议 payload、原始数据和归一化请求三种语义。这会把大量 `isinstance` 判断传播到请求层和报告层。

### 2.5 多轮实现和 per-user replay 是两套部分重叠的引擎

当前：

- `MultiTurnBenchmark` 用 multiprocessing queue 管理 conversation、turn 和 client。
- `ModelBenchmark.benchmark_user_replay` 用 asyncio worker pool 管理 user group 内串行。

两者都在解决“分组内串行、分组间并发”，但请求上下文、错误策略、节拍、指标和进程模型都不同。新的真实流量回放不应选其中一个继续加 `if`，而应统一为会话状态机。

当前还有两个会影响测试语义的具体问题：

- `benchmark_user_replay` 只在每个 user group 内逐条 `await request_func`，没有根据相邻轮的历史时间或显式 think-time policy 等待。`request_rate` 在这条路径中只进入结果字段，不控制发送节拍。
- `MultiTurnBenchmark.client_main` 在每个 client 内独立请求后 sleep。因此配置值不是严格的全局 RPS，并且节拍包含了服务响应时间，本质上是每 client 的闭环 pacing。

### 2.6 结果输出没有明确的事实层次

`SaveResult` 同时包含：

- CSV/SQLite 持久化。
- JSON summary 输出。
- Excel 导出。
- SQL 查询。
- SLO 下最大并发计算。
- MySQL 推送。

这将“保存原始事实”、“计算派生结果”、“查询”和“展示”混成了一个类。

## 3. 先统一概念，再设计类

项目中最需要稳定的不是类名，而是下列概念。

| 概念 | 含义 | 不应与什么混用 |
|---|---|---|
| `Run` | 一次完整测试运行 | Sweep 中的多个负载点 |
| `Trial` | Run 内一个固定负载参数的试验点 | 单请求 |
| `Logical Request` | workload 产生的一次请求需求 | 一次 HTTP 执行 |
| `Attempt` | Logical Request 的一次真实协议/HTTP 执行 | 重试后的最终逻辑结果 |
| `Session` | 一个有独立生命周期的会话 Trace | API key/tenant |
| `Turn` | Session 中的一次请求 | user/assistant 消息条数 |
| `Active session` | 已启动但未结束，包括 THINKING 的 session | in-flight request |
| `Logical request rate` | 首次进入执行的逻辑请求数/秒 | attempt send rate |
| `Attempt send rate` | 实际协议/HTTP 执行次数/秒 | logical request/session arrival rate |
| `Session arrival rate` | 新 session 首轮数/秒 | request rate |
| `Protocol` | OpenAI chat/embedding/rerank 等 wire format | vLLM/SGLang 负载模型 |
| `Report` | 面向人的观点和排版 | 原始事件和持久化 schema |

CLI、配置、数据表和类名应使用同一套词汇。特别是 `max_concurrency` 必须明确是 `max_in_flight_requests` 还是 `active_sessions`。

### 3.1 概念层级：Run、Trial、Session、Turn、Request

这几个词描述的是不同层级的对象，不能因为当前代码把它们放在同一个 Runner 中，就把它们当作同义词。推荐使用下面的包含关系：

```mermaid
flowchart TB
    R[Run<br/>一次完整测试运行] --> T1[Trial A<br/>固定负载参数]
    R --> T2[Trial B<br/>固定负载参数]
    T1 --> S1[Session 1<br/>独立生命周期]
    T1 --> S2[Session 2<br/>独立生命周期]
    S1 --> U11[Turn 1]
    S1 --> U12[Turn 2]
    S2 --> U21[Turn 1]
    U11 --> Q11[Logical Request]
    U12 --> Q12[Logical Request]
    U21 --> Q21[Logical Request]
    Q11 --> A11[Attempt 1..N]
```

语义约束如下：

| 层级 | 必须回答的问题 | 典型标识 | 生命周期结束条件 |
|---|---|---|---|
| `Run` | 这次完整压测是谁发起、使用了什么配置 | `run_id` | 所有 Trial 结束且结果已落库 |
| `Trial` | 在一个固定负载参数下，测得了什么 | `trial_id` | warmup、steady、drain 和汇总完成 |
| `Session` | 哪一条会话 Trace 被回放、是否仍占用用户槽位 | `session_id` | 没有下一轮，或被错误策略终止 |
| `Turn` | 会话中的第几次请求、何时允许发送 | `turn_id`、`ordinal` | 其 Request attempt 按错误策略结束 |
| `Logical Request` | workload 的一次请求需求最终如何结束 | `request_id` | 产生且仅产生一个逻辑 terminal outcome |
| `Attempt` | 哪一次 HTTP/协议执行发生了什么 | `attempt_id` | 每次执行产生一个 attempt terminal event |

一个 `Trial` 可以没有 `Session`（例如独立请求数据集），也可以包含多个 `Session`；一个 `Session` 至少包含一个 `Turn`。一个 Turn 对应一个 Logical Request；重试复用同一个 `request_id`，只创建新的 `attempt_id`。报告的 total/success/failed 按 Logical Request 计数，attempt/retry 另行统计。流式响应中的 chunk/token 不是新的 Request、Attempt 或 Turn，而是该 Attempt 的子事件。

准入阶段的 `reject` 是 Logical Request 的独立终态，不算 HTTP failed；`defer` 是中间状态；defer 到 Trial 边界仍未准入时记为 `expired`。三者不能伪装成 protocol/HTTP 错误。

`Run` 与 `Sweep` 的关系也必须显式：`Sweep` 是应用层编排动作，可以创建多个相互独立的 `Run`，也可以在一个 Run 内创建多个 Trial；它本身不是一次服务请求，也不是结果表中的 Request 记录。若产品需要把多个 Run 放在同一批次比较，应另设 `sweep_id` 或 `campaign_id`，不要复用 `run_id`。

### 3.2 一个 Run 的阶段与 Trial 的边界

`Run` 表示用户发起的一次完整任务，`Trial` 表示其中一个固定参数点。预热、稳态和排空属于 Trial 的阶段，不应被建模为不同的 Run：

```mermaid
stateDiagram-v2
    [*] --> RUN_CREATED
    RUN_CREATED --> TRIAL_WARMUP: create first Trial
    TRIAL_WARMUP --> TRIAL_STEADY: warmup complete
    TRIAL_STEADY --> TRIAL_DRAIN: stop new arrivals
    TRIAL_DRAIN --> TRIAL_COMPLETED: in-flight/active work drained
    TRIAL_COMPLETED --> TRIAL_WARMUP: next Trial in same Run
    TRIAL_COMPLETED --> RUN_COMPLETED: no remaining Trial
    RUN_COMPLETED --> [*]
```

阶段语义：

- `warmup`：允许建立连接、填充缓存和 JIT，但默认不计入正式吞吐和分位数；仍应记录事件。
- `steady`：固定负载参数下的正式观测窗口，所有 SLO 和主报告指标从这里计算。
- `drain`：停止新的 admission/dispatch，等待已启动的 Request/Session 完成；超时要记录为 `drain_timeout`，不能静默截断。

因此，报告应至少能按 `run_id + trial_id + phase` 过滤。把每个 Sweep 点直接写成“一个 Run”，会丢失用户一次执行任务的整体边界；把 warmup 请求混入 steady，又会污染首包和吞吐指标。

### 3.3 Session、Turn 与 Request 的时序

多轮回放中，Session 是用户/会话的生命周期，Turn 是该生命周期内的一次请求机会，Request 是真正发到模型 API 的调用。`THINKING` 表示本轮已经完成但下一轮尚未到发送时刻，因此该 Session 仍然是 active：

```mermaid
sequenceDiagram
    participant P as Pending trace
    participant S as Session
    participant D as Scheduler
    participant H as HTTP/Protocol

    P->>S: SESSION_STARTED / admitted
    S->>D: Turn 1 READY
    D->>H: dispatch Request 1
    H-->>S: Request 1 completed
    S->>S: THINKING / wait think-time
    S->>D: Turn 2 READY
    D->>H: dispatch Request 2
    H-->>S: Request 2 completed
    S->>S: FINISHED
```

必须保持以下不变式：

1. 同一 Session 同时最多一个 `IN_FLIGHT` Turn；因此 `Turn 2` 的 `started` 不早于 `Turn 1` 的 `completed + think_time`。
2. Session 进入 `THINKING` 后仍计入 `active_sessions`，只有 `FINISHED` 或 `FAILED` 才释放 active slot。
3. `Request` 的 `started` 是实际开始 HTTP 调用的时间；`scheduled` 只是调度器授予发送资格的时间，两者不可混为发送速率。
4. 收到首 token 只发布 `REQUEST_FIRST_TOKEN`，不会结束 Request 或释放 in-flight 槽位；只有 completed/failed/cancelled 才是 terminal event。

单轮数据集可以省略 Session/Turn 语义，直接产生 Request；如果为了统一表结构补充 `session_id`，应标记为 synthetic，而不是伪装成真实会话。

### 3.4 两种“并发”不是一个计数器

`max_in_flight_requests` 和 `max_active_sessions` 分别约束不同资源，必须使用不同字段、指标和事件：

```mermaid
flowchart LR
    A[Session admission] -->|占用/释放| B[active_sessions]
    C[Request dispatch] -->|开始请求到 terminal| D[in_flight_requests]
    B -. 可包含 THINKING .-> A
    D -. 只包含正在 HTTP 执行 .-> C
```

| 名称 | 计数范围 | 何时 +1 | 何时 -1 | 典型用途 |
|---|---|---|---|---|
| `active_sessions` | 已 admit 且未结束的 Session | `SESSION_STARTED` | `SESSION_FINISHED/FAILED` | 在线用户容量、闭环会话模型 |
| `in_flight_requests` | 已开始但未 terminal 的 Request | `REQUEST_STARTED` | `REQUEST_COMPLETED/FAILED/CANCELLED` | 客户端保护、HTTP 并发上限 |
| `ready_turns` | 已启动且等待发送的当前 Turn | 进入 READY | dispatch 或 Session 结束 | 会话排队和调度公平性 |
| `pending_traces` | 尚未 admit 的 Trace | 数据源可取但未启动 | admit 或丢弃 | 观测输入是否耗尽 |

例如配置：

```toml
[workload]
kind = "session-request-rate"
max_active_sessions = 100     # 用户模型上限
max_in_flight_requests = 32    # HTTP 请求上限
```

当 `active_sessions=100` 但 `in_flight_requests=0` 时，仍然可能有 100 个处于 THINKING 的会话；当 `in_flight_requests=32` 但 `active_sessions=1` 时，说明是单会话以外的独立请求或数据模型配置错误。两者不能通过一个 `max_concurrency` 字段表达，也不应在报告中合并为“并发数”。旧 CLI 的 `--max-concurrency` 只能作为兼容别名，并必须在解析后明确映射到其中一个 canonical 字段，否则应拒绝启动。

### 3.5 Request rate 与 Session arrival rate

两种速率的分子不同：

```text
admitted_logical_request_rate = count(first ATTEMPT_STARTED per request_id) / elapsed_steady_seconds
attempt_send_rate = count(ATTEMPT_STARTED) / elapsed_steady_seconds
session_arrival_rate = count(SESSION_STARTED) / elapsed_steady_seconds
```

`SESSION_STARTED` 仅在新 Session 真正被 admit 且其首轮获得发送资格时产生；从 pending trace 读入内存不算 arrival。多轮 Session 中，后续 Turn 会增加 Logical Request 和 Attempt，重试只增加 Attempt，不会增加 Logical Request 或 session arrival。

```mermaid
xychart-beta
    title "一个两轮会话对两种速率的贡献"
    x-axis [t0, t1, t2, t3]
    y-axis "累计事件数" 0 --> 4
    line "SESSION_STARTED" [0, 1, 1, 1]
    line "REQUEST_STARTED" [0, 1, 2, 2]
```

在上图中，`t0` 到 `t3` 只有一次 Session arrival，但有两次 Request dispatch。因此不能用 request rate 推导在线用户进入速率，也不能用 session arrival rate 替代模型 API 的实际请求负载。

对于 `SessionRequestRate(R)`，R 表示全局 attempt dispatch 的目标速率；Session 内部仍需串行，重试也消费 dispatch permit。报告必须同时给出 admitted Logical Request rate 和 attempt send rate。对于 `FixedActiveSessions(N)`，N 表示 active slot 数量，实际速率由服务响应时间、think time、Session 长度和错误策略共同决定。READY 队列为空时，未发出的 permit 应记为 unmet，不得累积成之后的 burst。

### 3.6 Protocol、Load policy 与数据模型正交

`Protocol` 只回答“如何编码和解析 wire format”，不回答“什么时候发送、是否多轮、如何限流”。`LoadPolicy` 只回答“什么时候哪个 Request/Session 获得发送资格”，不关心 OpenAI chat 还是 embedding。数据集适配器则只负责把原始记录归一化为 RequestTemplate 或 ConversationTrace：

```mermaid
flowchart TB
    DS[Dataset adapter<br/>ShareGPT / trace log / synthetic] --> N[Normalized workload<br/>RequestTemplate / ConversationTrace]
    LP[Load policy<br/>FixedInFlight / RequestRate / FixedActiveSessions] --> SCH[Scheduler]
    N --> SCH
    SCH --> RS[RequestSpec]
    RS --> P[Protocol adapter<br/>OpenAI chat / embedding / rerank]
    P --> T[Transport<br/>HTTP / SSE]
```

因此以下组合都应是合法的：

- `ConversationTrace + OpenAI chat + FixedActiveSessions`。
- `RequestTemplate(EmbeddingInput) + OpenAI embeddings + RequestRate`。
- `ConversationTrace + MindIE chat + TimestampReplay`。

如果某个类名同时出现 `openai`、`multi_turn`、`dynamic`、`sqlite` 等词，通常说明它跨越了多个正交概念，应优先拆分，而不是继续添加模式分支。

### 3.7 Report 不是事实表的别名

原始事件和结果仓库保存“发生了什么”，Report 保存“如何向人解释”：

```mermaid
flowchart LR
    E[BenchmarkEvent<br/>不可变事实] --> R[Reducers<br/>request/session/system metrics]
    E --> S[Raw event sink<br/>JSONL/SQLite]
    R --> F[Fact tables<br/>request/session/trial]
    F --> Q[Report query/model<br/>观点、分位数、SLO]
    Q --> O[Console / HTML / Excel]
```

`Report` 可以包含“P99 超过阈值”“最大通过并发”“某 Trial 未达到目标 RPS”等派生观点，但这些观点必须能回指 `run_id/trial_id` 和事实指标。报告格式、列顺序和排版可以变化；`RequestResult`、事件 envelope 和仓库事实 schema 则应保持向后兼容。不要把 HTML 字段名、Excel 列名反向当作领域模型字段。

### 3.8 Canonical 命名规则

同一概念在四个边界使用同一词根，旧名称只存在于兼容层：

| 领域概念 | CLI/config | 数据表/事件 | Python 类型/服务 |
|---|---|---|---|
| 一次完整运行 | `run-id` | `run_id` | `Run`, `RunService` |
| 固定参数点 | `trial` | `trial_id` | `Trial`, `RunTrial` |
| 模型调用 | `request-rate` | `request_id` | `RequestSpec`, `RequestResult` |
| 会话 | `active-sessions` | `session_id` | `Session`, `SessionLifecycle` |
| 会话中的请求 | `turn` | `turn_id`, `turn_ordinal` | `Turn` |
| HTTP 并发 | `max-in-flight-requests` | `in_flight_requests` | `MaxInFlightRequests` |
| 在线会话并发 | `max-active-sessions` | `active_sessions` | `MaxActiveSessions` |
| 模型线协议 | `protocol=openai-chat` | `protocol` | `ProtocolAdapter` |
| 人类可读结果 | `report/export` | `report_*`（派生） | `ReportModel`, `Reporter` |

禁止将以下旧词带入新核心：`user` 代替 `session`、`conversation` 代替 `turn`、`concurrency` 代替未说明的计数器、`mode` 同时表示数据形态和负载策略。兼容旧 CLI 时，在边界处完成一次显式翻译并记录 warning，领域层只接收 canonical 名称。

## 4. 目标分层和依赖方向

```mermaid
flowchart TB
    CLI[Presentation: CLI / console] --> APP[Application: use cases]
    APP --> DOMAIN[Domain: model / policy / event]
    APP --> PORTS[Ports: Protocol interfaces]
    ADAPTERS[Adapters: dataset / HTTP / SQLite / report] --> PORTS
    ADAPTERS --> DOMAIN
    DOMAIN -. no dependency .-> CLI
    DOMAIN -. no dependency .-> ADAPTERS
```

依赖规则：

1. `domain` 不引用 argparse、Pydantic、aiohttp、pandas、SQLite、tqdm。
2. `application` 只依赖 domain 和 port 接口，不直接依赖 OpenAI 或 SQLite 实现。
3. adapter 实现 port，它可以依赖外部库。
4. CLI 只解析输入、调用 use case 并决定 exit code。
5. 统计、存储、打印都是事件流的消费者，不被 HTTP client 回调或反向调用。

### 4.1 建议目录

```text
benchmark/
  cli/
    main.py
    commands/
      run.py
      dataset.py
      report.py
      export.py
      compare.py
  config/
    models.py
    loader.py
    validation.py
    legacy.py
  domain/
    models.py              # RunId, Trial, RequestSpec, Result, Trace, Turn
    events.py              # BenchmarkEvent and typed payloads
    errors.py
    policies/
      context.py
      retry.py
      think_time.py
      stop.py
  application/
    run_benchmark.py       # one trial orchestration
    run_sweep.py
    inspect_dataset.py
    build_report.py
    services.py            # dependency container / factories
  scheduling/
    engine.py              # generic event loop
    lifecycle.py           # request/session state transitions
    policies/
      fixed_concurrency.py
      request_rate.py
      timestamp_replay.py
      active_sessions.py
      session_request_rate.py
  ports/
    dataset.py
    transport.py
    clock.py
    event_sink.py
    repository.py
    reporter.py
  adapters/
    datasets/
      openai_messages.py
      sharegpt.py
      synthetic.py
      trace_log.py
    protocols/
      openai_chat.py
      openai_embeddings.py
      openai_rerank.py
      mindie.py
    transport/
      aiohttp_transport.py
    persistence/
      sqlite_repository.py
      mysql_repository.py
      jsonl_event_sink.py
    reports/
      console.py
      html.py
      excel.py
      csv.py
  metrics/
    reducers.py
    request_metrics.py
    session_metrics.py
    system_metrics.py
    slo.py
```

`stats` 中用于生成合成数据的概率分布建议移到 `domain/distributions.py` 或 `datasets/synthetic/distributions.py`，因为它不是结果统计。

## 5. 核心领域模型

不要让一个宽泛的 `SampleRequest` 贯穿所有层。建议至少分为以下不可变模型：

```python
@dataclass(frozen=True)
class Message:
    role: str
    content: object

@dataclass(frozen=True)
class ChatInput:
    messages: tuple[Message, ...]
    tools: tuple[ToolDefinition, ...] = ()

@dataclass(frozen=True)
class EmbeddingInput:
    texts: tuple[str, ...]

@dataclass(frozen=True)
class RerankInput:
    query: str
    documents: tuple[str, ...]

@dataclass(frozen=True)
class AudioInput:
    content_ref: str
    format: str

ModelInput = ChatInput | EmbeddingInput | RerankInput | AudioInput

@dataclass(frozen=True)
class RequestTemplate:
    request_id: str
    input: ModelInput
    expected_input_tokens: int | None
    max_output_tokens: int | None
    metadata: Mapping[str, object]

@dataclass(frozen=True)
class Turn:
    turn_id: str
    ordinal: int
    request: RequestTemplate
    historical_created_at: datetime | None
    historical_completed_at: datetime | None

@dataclass(frozen=True)
class ConversationTrace:
    session_id: str
    user_key: str | None
    turns: tuple[Turn, ...]
    metadata: Mapping[str, object]

@dataclass(frozen=True)
class RequestSpec:
    # 已经由调度器决定可发送，但尚未转为 wire payload
    run_id: str
    trial_id: str
    request_id: str
    attempt_id: str
    session_id: str | None
    turn_id: str | None
    template: RequestTemplate

@dataclass(frozen=True)
class RequestResult:
    request_id: str
    attempt_id: str
    outcome: str
    started_mono_ns: int
    first_token_mono_ns: int | None
    completed_mono_ns: int
    prompt_tokens: int | None
    completion_tokens: int | None
    cached_tokens: int | None
    status_code: int | None
    error_type: str | None
```

设计要点：

- `RequestTemplate` 是协议无关的输入，不包含 URL、API key 或 aiohttp session。`ModelInput` 应用受控的可辨别联合表达 chat/embedding/rerank/audio/multimodal，不能退回一个任意 `object` 或 `prompt` union。
- `RequestSpec` 是某次运行的 attempt，必须带 `run_id/trial_id/request_id/attempt_id`。
- `ConversationTrace` 表达会话语义；单轮数据集可直接产生 `RequestTemplate` 流。
- `RequestResult` 保存原始计时点和计数，TTFT/E2E/TPOT 是派生值，不应只保存派生值。
- 持续时间使用 monotonic clock，跨系统对齐另存 wall clock，不混用 `time.time()` 和 `perf_counter()` 相减。

## 6. 运行管线与公共抽象

```mermaid
flowchart LR
    A[Dataset reader] --> B[Record adapter]
    B --> C[Transforms / workload builder]
    C --> D[Selector / orderer]
    D --> E[Controller / scheduling policies]
    E --> F[RequestSpec]
    F --> G[Protocol / middleware / transport]
    G --> H[Response observer / decoder]
    H --> I[BenchmarkEvent stream]
    I --> J[Metrics / repository / subscribers]
    J --> K[Sink / reporter / exporter]
```

### 6.1 应该抽象成公共部分的内容

| 公共能力 | 稳定契约 |
|---|---|
| 运行身份 | `run_id` / `trial_id` / `request_id` / `session_id` / `turn_id` |
| 请求生命周期 | ready, scheduled, started, first_token, chunk, completed, failed, cancelled |
| 会话生命周期 | created, ready, in_flight, thinking, finished, failed |
| 执行引擎 | 从调度器取 `RequestSpec`，调用 client，发布事件 |
| 时钟和随机源 | 可注入，使调度测试可重现 |
| 原始事件 | 协议无关、只追加、可重放 |
| 统计 reducer | `events -> metrics snapshot/final summary` |
| 结果仓库接口 | 按 run/trial/request/session 写入和查询 |
| SLO 判定 | 输入统计快照，输出 pass/fail 及证据 |

### 6.2 不应强行抽成同一个实现的内容

| 变化点 | 原因 | 正确形式 |
|---|---|---|
| ShareGPT/OpenAI log/合成数据 | 原始 schema 不同 | `DatasetAdapter` 插件 |
| OpenAI chat/embedding/rerank/audio | payload 和 stream 语义不同 | `ProtocolAdapter` 插件 |
| 固定请求并发/固定 RPS/活跃会话 | 调度约束不同 | `LoadPolicy` 策略 |
| SQLite/MySQL/JSONL | 事务和 schema 不同 | `ResultRepository/EventSink` adapter |
| Console/HTML/Excel | 观点和排版不同 | `Reporter/Exporter` adapter |
| 重试/会话结束/降级 | 业务语义不同 | 显式 `ErrorPolicy` |

公共的应该是接口和领域事件，不是一个带几十个 `if mode == ...` 的基类。

这些变化点统一称为固定主流程中的强类型 Hook Slot，绑定到 Slot 的实现称为 Plugin。
不同类别有不同 factory contract、配置 schema、capability 和生命周期，不使用一个
`hook(stage: str, mutable_context: dict)`。Reader/Adapter/Selector/Controller/Protocol
等通常单选；Transform/Middleware/Observer/Subscriber/Sink/Exporter 可以绑定多个。

所有 Plugin 从分类 Registry 解析，由唯一 composition root 构造只读 ComponentGraph。
Run 开始前必须完成 capability 校验、记录名称/版本/配置/顺序并冻结；运行期间不能
新增、替换或重排 Plugin。内建组件通过显式 bootstrap 注册，仓库外扩展再使用
Python entry points，不能依赖偶然 import 顺序。

Hook 不是任意代码都能截取和改写共享字典的全局回调。主流程先定义阶段、输入、输出、
状态所有者和允许的 command/event，再为真实变化点提供强类型 Slot：

| 主流程阶段 | 状态所有者 | Slot / Plugin | 基数 | 允许做什么 |
|---|---|---|---:|---|
| source resolve/read | dataset pipeline | Reader | 1 | 逐条读取 raw record，不解释业务 schema |
| adapt/normalize | dataset pipeline | RecordAdapter | 1 | raw record 转为协议无关 `ModelInput` |
| build/transform | prepared pipeline | Builder + Transform | 1 + 0..N | 形成 request/trace，并作确定性变换 |
| select/order | selection pipeline | Selector + Orderer | 1 + 1 | 决定选谁、以什么稳定顺序供给 |
| admission/dispatch | scheduler | Policy/Controller | 1/类 | 读取快照并返回 typed command |
| before/during/after attempt | request executor | Middleware + Observer | 0..N | 包装一次 attempt，或观察响应事件 |
| event reduction/persistence | event bus | Subscriber/Sink | 0..N | 消费已经发生的事实，不回写 scheduler |
| post-run output | persisted result store | Exporter/ResultSink | 0..N 次执行 | 从冻结事实生成/同步派生结果 |

因此“新增加载器/adapter/selector”仍然是实现固定接口并注册，主流程不改；但 Plugin 不能
绕过阶段契约直接修改 prepared DB、ready queue、请求终态或 Run manifest。多绑定 Slot 的
顺序和 criticality 必须冻结到 manifest；单绑定 Slot 若出现两个候选则启动前失败。

Request 生命周期也必须显式：

```text
PENDING -> READY -> ADMISSION_PENDING
                    |-> REJECTED
                    |-> DEFERRED -> READY
                    `-> ADMITTED -> SCHEDULED -> IN_FLIGHT -> STREAMING
                                                        |-> SUCCEEDED
                                                        |-> FAILED
                                                        |-> TIMED_OUT
                                                        `-> CANCELLED
```

Admission/Arrival/Dispatch/Error/Stop policy 读取 immutable runtime snapshot 并返回
受控 command；middleware 包装一次 attempt；response observer 只能观察流式进度；
subscriber 只消费状态转换成功后发布的事实。任何扩展都不能直接持有 scheduler 的
mutable ready queue、session map 或 in-flight map。

### 6.3 事件契约和热路径

`BenchmarkEvent` 应有统一 envelope：

```text
event_id, sequence, event_type, schema_version,
run_id, trial_id, request_id?, session_id?, turn_id?,
wall_time, monotonic_offset_ns, payload
```

payload 使用按 `event_type` 区分的强类型对象，不是任意字典。事件总线不应变成新的性能瓶颈：

- request/session terminal event 和统计必需事件不可丢失。
- SQLite/JSONL 写入使用单 writer、批量刷新，不在请求 coroutine 中等待磁盘事务。
- 进度刷新可以合并/限频，不必每个 chunk 重绘。
- 若逐 token chunk 事件量过大，可由 decoder 在 `RequestCompleted` 中携带紧凑的 token timestamp/ITL 序列；是否保存逐 chunk 事件作为独立调试选项。
- bounded queue 满时的策略必须显式：必需事件施加 backpressure，可合并的进度快照用最新值覆盖，不允许静默丢失原始结果。

应在报告中记录压测客户端自身的 CPU、内存、event-loop lag、sink queue high-water mark 和丢弃的非必需事件数，防止把客户端饱和误判为模型服务瓶颈。

## 7. 各模块设计

### 7.1 参数配置

配置层只做三件事：读取、合并、校验。不创建 HTTP client，不设环境变量，不连服务发现 model id。

配置优先级建议固定为：

```text
Pydantic defaults < TOML < environment/secrets < explicit CLI overrides
```

当前 `--config` 会忽略其他 CLI 参数，建议改为仅显式 CLI 值覆盖配置文件。API key 不应进入 `model_dump_json` 或持久化 `run_config`，应使用 `SecretStr` 并在记录前 redaction。

建议从以“旧 Runner 名称”分组，改为以“可独立变化的能力”分组：

```toml
[target]
base_url = "http://127.0.0.1:8000"
protocol = "openai-chat"
model = "model-name"
stream = true
timeout_s = 600

[dataset]
format = "auto"
adapter = "openai-messages"
path = "trace.jsonl"

[workload]
kind = "session-request-rate" # fixed-concurrency/request-rate/timestamp/active-sessions
request_rate = 20.0
arrival = "poisson"
max_in_flight_requests = 256
max_active_sessions = 1000
duration_s = 600

[session]
group_by = "conversation_id"
fallback_group_by = "token_name"
idle_split_s = 1800
context = "recorded-snapshot"
think_time = "recorded-completion-gap"
on_error = "end-session"

[measurement]
warmup_s = 60
steady_s = 480
drain_s = 60
percentiles = [50, 90, 95, 99]

[output]
repository = "sqlite"
path = "results/perf.db"
raw_events = true
console = true
reports = ["html"]
```

交叉校验应集中在 `validation.py`，例如：

- `active-sessions` 必须输入 `ConversationTrace`。
- `session-request-rate` 必须指定 READY 队列空时的计数行为。
- `recorded-completion-gap` 必须有 `historical_completed_at`。
- stream=false 时不应伪造 TTFT，而应将 TTFT 记为 not available。
- `max_active_sessions` 和 `max_in_flight_requests` 不能互相代替。

### 7.2 CLI

CLI 建议围绕用例，而不是围绕内部 Runner 类：

```text
perf run --config case.toml [--set workload.request_rate=20]
perf dataset inspect --config case.toml
perf dataset validate --config case.toml
perf report --run-id RUN_ID --format console
perf export --run-id RUN_ID --format html|xlsx|csv
perf compare --baseline RUN_A --candidate RUN_B
```

`static`/`dynamic`/`multi-turn` 可作为旧 CLI 的兼容别名，但新核心不应再使用它们决定数据类型和执行器类型。

CLI 的出口码应稳定：

- `0`：运行完成，SLO 通过。
- `2`：配置或数据校验失败。
- `3`：运行完成，SLO 未通过。
- `4`：目标服务或传输失败。
- `130`：用户中断。

### 7.3 数据集

数据集建议分为四步，不要全部放在 `DataLoaderBase.__init__` 里：

```text
resolve format -> read raw records -> adapt/normalize -> build -> validate/profile
-> select -> order
```

对外 port：

```python
class DatasetReader(Protocol):
    def read(self, source: DatasetSource) -> Iterable[RawRecord]: ...

class RecordAdapter(Protocol):
    def normalize(self, raw: RawRecord) -> NormalizedRequest: ...

class WorkloadDataset(Protocol):
    def iter_requests(self) -> Iterable[RequestTemplate]: ...
    def iter_traces(self) -> Iterable[ConversationTrace]: ...
    def profile(self) -> DatasetProfile: ...
```

`format` 只选择物理 Reader，本地文件/目录默认按路径严格自动推导；`adapter` 只解释
记录 schema，不绑定 target protocol。`openai-messages` 是项目统一的聊天/多模态
数据格式，同一内容可以放在 directory、JSON 或 JSONL 中。Alpaca、GSM8K、ShareGPT
等开源格式各自注册 adapter；共享 mapper 是实现细节，不再暴露 `recipe` 配置。
本地 path 是默认数据源；HuggingFace 是另一种可选 Reader，用于按固定
`dataset/config/split/revision` 流式读取 Hub 数据，不是“用 datasets 库流式加载所有
本地文件”的必经层。

`format=auto` 只根据可证明的物理事实推导：目录、文件后缀或显式 HuggingFace source。
它不扫描首条内容猜测 adapter，因为这会让空集、混合 schema 和依赖版本改变结果。
`adapter` 默认由配置显式选择；未来若做自动推导，也只能由带置信度和冲突检测的
detector Slot 完成，并把选择依据/版本冻结，无法唯一判断时显式失败。

对外只有三层名称：

1. `format`：怎么读取 bytes/rows，例如 directory、json、jsonl、parquet、huggingface；
2. `adapter`：记录字段是什么意思，例如 openai-messages、ShareGPT、Alpaca；
3. `ModelInput` / workload unit：统一语义，例如 chat、embedding、rerank 以及
   IndependentRequest/ConversationTrace。

原来的 recipe 若只是固定字段映射，应收进 adapter 的私有实现；只有可复用、可配置、
确实改变 canonical workload 的变换才保留为 Transform Plugin。内部私有格式不再各建
adapter：`costrict`、`code-review`、`filtered`、`jsonkv`、`mediway`、`sale-agent` 和
`sznsh` 先离线转换为 `openai-messages`。`time-replay` 也不再是数据 adapter：历史 chat
使用 `openai-messages`，completion 使用 `openai-completions`；回放时间、采样和顺序由
workload、selector、orderer 表达。

Adapter 统一输出协议无关的 `ModelInput`。Builder 根据 workload capability 选择
IndependentRequest 或 ConversationTrace；缺少会话分组/排序字段时启动前失败，
不得扫描首条记录猜测语义。Selector 和 Orderer 位于 prepared dataset 之后，Reader
和 Adapter 不再实现 shuffle/sample/slice。

dataset 与 protocol 没有名称级或实现级依赖，只有启动前的 capability 校验：adapter
可能产生 `{chat}`、`{embedding}` 或 `{rerank}`，protocol 声明自己能完整接受哪些
`ModelInput` kind。校验要求 adapter 输出集合是 protocol 输入集合的子集；它不允许
adapter 读取 protocol 配置，也不允许靠名称相等耦合两者。

Prepared manifest 不是要求用户手写的数据映射配置，而是 prepare 阶段自动产生的
可追溯事实，至少记录 source hash、reader/adapter/builder/transform 的名称/版本/配置/
顺序、tokenizer 指纹、计数、拒绝原因和 prepared hash。Selection manifest 再记录
selector/orderer、seed、候选范围、selected unit ID hash、rank range。相同输入、配置、
seed、依赖指纹应得到相同 manifest 和顺序；例如 1 万条中选择 1 千条时，`first-n`
按 prepared 稳定序取前 1 千，seeded random 按稳定 unit ID 排名且同 seed 固定，最后由
orderer 决定发送供给顺序。所有步骤使用 SQLite/迭代器外存处理，不能全量装入内存。

对真实日志适配器，数据处理应显式记录：

- 会话分组键和切分规则。
- 稳定排序键，例如 `(created, id)`。
- 去重、取消、超时、重试样本的处理规则。
- 脱敏前后 token 分布偏差。
- 输入/输出 token、轮数、think time、burst 的画像。
- 原始数据指纹和适配器版本，保证可追溯。

### 7.4 打流模式与调度器

调度器的职责是管理“什么时候哪个请求可发送”，不负责 HTTP、解析、统计和 SQLite。

建议的基础端口：

```python
class LoadPolicy(Protocol):
    async def next_action(self, state: RuntimeState) -> ScheduleAction: ...
    def on_event(self, event: BenchmarkEvent) -> None: ...
```

对单轮工作负载，`LoadPolicy` 可以直接决定 request dispatch。对会话工作负载，内部必须明确分开两个决策：

- `SessionAdmissionPolicy`：何时从待回放 Trace 源引入新 session，并限制 active session/待发首轮数。
- `TurnDispatchPolicy`：何时从已 READY 的 session 中选择当前 turn 发送。

两者可以在一个 workload policy 中组合，但统计和事件必须分开 session admitted 与 turn dispatched，否则无法正确得到 session arrival rate。

应作为独立策略实现的打流模式：

| 策略 | 控制量 | 是否反馈服务速度 | 主要用途 |
|---|---:|---|---|
| `FixedInFlight` | in-flight request | 闭环 | 独立请求最大吞吐 |
| `RequestRate` | requests/s | 开环 | 独立请求过载边界 |
| `TimestampReplay` | 历史请求时间 | 开环 | 单请求到达节拍回放 |
| `FixedActiveSessions` | active sessions | 会话闭环 | 真实多轮在线用户容量 |
| `SessionRequestRate` | global requests/s | 全局开环、会话内闭环 | 多轮流量下的排队和过载 |

Sweep 和 SLA auto tuning 不是打流策略，而是在 `application/run_sweep.py` 中多次调用 `RunTrial`。它们只消费 `TrialSummary`，不应知道数据偏移、aiohttp 或 SQLite。

### 7.5 发送请求引擎

请求执行引擎建议保持很薄：

```python
class RequestExecutor:
    def __init__(self, client: InferenceClient, events: EventPublisher): ...

    async def execute(self, spec: RequestSpec) -> RequestResult:
        # publish REQUEST_STARTED
        # consume protocol-neutral response events
        # publish FIRST_TOKEN / CHUNK / COMPLETED / FAILED
        ...
```

并发限制是 scheduler/runtime 的责任，连接池是 transport 的责任，payload 是 protocol adapter 的责任。不要再将三者合成一个 request function。

### 7.6 协议编码器和响应解析器

每个协议 adapter 内部再分两块：

```python
class RequestEncoder(Protocol):
    def encode(self, spec: RequestSpec, target: TargetConfig) -> HttpRequest: ...

class ResponseDecoder(Protocol):
    def feed(self, chunk: bytes, received_mono_ns: int) -> list[ResponseEvent]: ...
    def finish(self, received_mono_ns: int) -> list[ResponseEvent]: ...
```

`ResponseEvent` 可包含 `FirstOutput`、`TextDelta`、`ReasoningDelta`、`ToolCallDelta`、`Usage`、`Completed`、`ProtocolError`。

这样可以用保存的 SSE chunk fixture 离线验证：

- `[DONE]` 和 finish reason 是否正确完成。
- reasoning/tool call 是否应触发 first output。
- usage-only chunk 是否正确记录 token。
- 非流式 JSON 与 SSE 是否归一化为同类事件。
- 协议错误与 HTTP/超时/取消是否分类。

### 7.7 结果统计

统计层不应接收一个已经被协议函数计算好的宽表对象，而应消费事件。建议分为三级 reducer：

| 级别 | 输入 | 输出 |
|---|---|---|
| Request | request lifecycle events | TTFT、E2E、ITL/TPOT、token、outcome |
| Session | request summary + session events | 总轮数、完成时长、成功率、think/wait |
| System/Trial | request/session/system samples | RPS/TPS、active sessions、queue、错误率、SLO |

在线 reducer 用于进度和停止策略，离线 reducer 用原始事件产生最终可复现报告。两者必须共用同一套指标公式，并用 golden event stream 验证结果一致。

新多轮回放至少要增加：

- `target_active_sessions` / 时间加权 `actual_active_sessions`。
- `target_request_rate` / `admitted_logical_request_rate` / `attempt_send_rate`；兼容字段
  `actual_request_rate` 明确定义为 `admitted_logical_request_rate` 的别名。
- `session_arrival_rate`。
- `ready_queue_size` / `ready_queue_empty_count` / `unmet_send_tokens`。
- session duration P50/P95/P99、session success rate。
- 请求失败、会话失败和压测器保护终止分开计数。
- offered/admitted/rejected/expired Logical Request 与 attempts/retries 分开计数。
- `request_throughput` 和 goodput 按成功 Logical Request 计算；attempt send rate 是独立诊断，不能用重试放大吞吐。

### 7.8 结果存储与数据持久化

建议把 SQLite 作为默认的本地 canonical store，不再以 CSV/Excel 作为事实来源。最小 schema：

```text
runs
  run_id, config_json, config_hash, dataset_hash, tool_version,
  target_snapshot, environment_snapshot, started_at, finished_at, status

trials
  trial_id, run_id, workload_kind, workload_params_json,
  phase_windows_json, status

logical_requests
  request_id, trial_id, session_id, turn_id, outcome,
  offered_at, completed_at, terminal_attempt_id, attempt_count, retry_count

request_results (attempt facts)
  attempt_id, request_id, trial_id, session_id, turn_id, outcome,
  scheduled_at, started_at, first_token_at, completed_at,
  prompt_tokens, completion_tokens, cached_tokens,
  http_status, error_type, error_message

session_results
  session_id, trial_id, started_at, completed_at,
  turns_started, turns_completed, outcome, error_type

metric_points
  trial_id, scope, scope_id, metric, statistic, value, unit, window

post_process_executions
  execution_id, run_id, kind, plugin_name, plugin_version, config,
  status, artifact_path, artifact_hash, started_at, completed_at, error

events (optional but recommended)
  seq, run_id, trial_id, event_type, wall_time, mono_offset_ns, payload_json
```

持久化规则：

- 事件和 request/session 事实是可重算的源数据。
- percentile 等派生指标可以缓存，但必须标记 metric schema/version。
- `config_json` 保存经校验且脱密的 effective config，同时保存 hash。
- 原始 prompt/response 默认不入库；若要保存，必须显式开启、脱敏、设置保留期。
- SQLite 写入由单一 async sink 或专用 writer 执行，executor 不得自己建表。
- MySQL 同步应作为运行后复制或独立 sink，不让远端故障污染核心测量时延。
- Run manifest 只记录压测执行前冻结、且实际影响该 Run 的绑定。之后每次 export/sync
  都是独立 Post-process Execution；重复执行必须追加事实，不能改写原 Run manifest，
  也不能用“当前可用 exporter catalog”冒充已经发生的执行。

### 7.9 报告打印与报告导出

两者应共用 query/view model，但不共用排版代码：

```text
ResultRepository -> ReportQueryService -> ReportModel -> renderer
```

- Console reporter：运行中只打印进度和少量稳定指标，结束时打印完整 summary。
- HTML reporter：负载点曲线、分位数、过载恢复、数据集画像和配置快照。
- Excel/CSV exporter：给下游分析的稳定表格 schema，不在 exporter 内重新定义 SLO 算法。
- Compare service：在 report model 层对齐 baseline/candidate，而不在 HTML 模板内做数据清洗。

这样 `perf report/export` 可以对历史 `run_id` 重复执行，无需再压测。

## 8. 真实多轮流量回放如何落到新架构

### 8.1 会话状态机

```mermaid
stateDiagram-v2
    [*] --> CREATED
    CREATED --> READY: session admitted
    READY --> IN_FLIGHT: scheduler grants send
    IN_FLIGHT --> THINKING: response completed
    IN_FLIGHT --> FAILED: error policy ends session
    THINKING --> READY: think time elapsed and has next turn
    THINKING --> FINISHED: no next turn
    FAILED --> [*]
    FINISHED --> [*]
```

状态转换必须由事件驱动。收到首 token 不能将会话从 `IN_FLIGHT` 移出，只有 response completed/failed/cancelled 可以。

### 8.2 三个独立策略点

真实回放不应被写成一个巨大的 `RealTrafficReplayRunner`，而应组合：

1. `ContextPolicy`
   - `RecordedSnapshot`：每轮直接使用日志中的完整 messages，性能模型横向对比的默认值。
   - `AppendActualOutput`：把当前模型输出加入后续轮，只用于 Agent/内容闭环。
2. `ThinkTimePolicy`
   - `RecordedCompletionGap`、`Fixed`、`Distribution`、`Zero`、`ApproximateArrivalGap`。
3. `ErrorPolicy`
   - `EndSession`、`RetryTurn`、`SkipTurn`、`AbortTrial`，必须配置且进入报告。

### 8.3 固定活跃会话

`FixedActiveSessions(N)` 维护 N 个已 admit 的 session。session 在 THINKING 时仍占用 active slot；只有 FINISHED/FAILED 才释放 slot 并从 trace source 补入新 session。

这里的 N 不能使用请求 semaphore 实现。两种限制可同时存在：

```text
active_sessions = 100
max_in_flight_requests = 32
```

前者表达用户模型，后者是压测器保护或额外试验约束。

### 8.4 会话感知的固定 RPS

`SessionRequestRate(R)` 产生全局 send token，每个 token 只能从 READY session 中取一个当前 turn：

```text
tick -> READY non-empty -> dispatch one current turn
tick -> READY empty     -> record unmet token; do not accumulate debt
```

不得将 token 累积后补发，也不得跳过会话当前轮。READY 持续积压、active session 上限、队列上限和未满足 token 都应发布事件。

这个模式需要区分 `pending traces` 与 `READY turns`。未启动 Trace 不计入 active sessions；它的首轮也必须获取 send token，在真正 dispatch 时才产生 `SESSION_STARTED`。`SessionAdmissionPolicy` 决定一个 token 应优先选择已启动会话的 READY turn，还是启动新 Trace，并受 `max_active_sessions` 约束。默认策略应在配置和报告中明示，因为它会直接改变 session arrival rate 和会话完成率。

### 8.5 多轮执行不应默认使用多进程

对 I/O 密集的 HTTP 压测，首先使用单进程 asyncio scheduler，这样会话状态、全局 RPS token 和事件次序最清晰。只在客户端 CPU、网卡或单 event loop 确认成为瓶颈时，再将 worker 水平扩展作为可选 runtime adapter。

若多进程是必需，中央 scheduler 仍必须拥有全局负载策略，worker 只执行已授权的 `RequestSpec`，不能每个 client 各自 sleep 产生 RPS，否则总速率和分布都会改变。

## 9. 现有代码到目标模块的映射

| 现有位置 | 目标位置 | 处理方式 |
|---|---|---|
| `main.py` | `cli/main.py` + `application/services.py` | 剥离服务发现、tokenizer 和 runner 组装 |
| `config/args_parser.py` | `cli/commands/*` + `config/legacy.py` | CLI 不再手工重建整个 ConfigModel |
| `config/config_model.py` | `config/models.py` | 按 target/dataset/workload/session/measurement/output 分组 |
| `data_loader/base.py` | `ports/dataset.py` + `domain/models.py` | 移除 mode-aware 输出和 union prompt |
| `data_loader/*` | `adapters/datasets/*` | 保留格式特有逻辑，统一输出 |
| `runner/executor/controller.py` | `scheduling/policies/request_rate.py` | 保留到达节拍算法，改用 Clock/RNG port |
| `runner/dynamic.py` | `application/run_benchmark.py` + `run_sweep.py` | 拆出 trial orchestration、sweep 和 export |
| `runner/multi_turn.py` | compatibility facade | 过渡期翻译旧配置后调用新 use case |
| `executor/benchmark.py` | scheduler + executor + sinks | 按请求生命周期拆分 |
| `executor/multi_turn_benchmark.py` | `scheduling/lifecycle.py` + session policies | 保留会话语义，退役独立多进程引擎 |
| `request_func/*` | `adapters/protocols/*` + `transport/*` | 分离 encoder/decoder/HTTP |
| `stats/accumulator.py` | `metrics/reducers.py` | 改为消费事件，保持公式兼容 |
| `stats/metrics.py` | `metrics/*` + `adapters/reports/console.py` | 分离计算、序列化和打印 |
| `utils/saver.py` | repositories + report query + exporters | 以 use case 代替万能 SaveResult |
| `utils/export/*` | `adapters/reports/*` | 只消费 ReportModel |

## 10. 渐进重构路线

不建议一次重写。以“旧 CLI 继续可用，新核心逐步接管”为约束。

### Phase 0：冻结行为基线

- 选择 3 个小型固定 fixture：单轮 stream、多轮、失败/超时。
- 保存协议 chunk、请求结果和 summary golden data。
- 将现有指标公式、字段单位和错误语义写成 contract tests。
- 记录已知错误，不要为了 golden 而永久保留错误。

完成标志：重构前后能用同一批 fixture 对比 request 数、成功/失败数和核心指标。

### Phase 1：建立新配置和领域模型

- 引入 Run/Trial/Request/Session/Turn ID。
- 定义 `RequestTemplate`、`ConversationTrace`、`RequestSpec`、`RequestResult`。
- 实现 legacy config translator，旧 TOML/CLI 翻译为新 effective config。
- 数据加载器先通过 adapter 转为新模型，不立即删旧类。

完成标志：数据集输出不再依赖 `benchmark_mode`。

### Phase 2：拆分协议与传输

- 先迁移 `openai-chat`，拆 encoder/decoder/aiohttp transport。
- 用保存的 SSE fixture 测 decoder。
- 使用 fake transport 测 RequestExecutor 的 started/first-token/completed/failed 事件。
- 其他协议逐个迁移，旧 registry 可临时包装新 client。

完成标志：协议解析测试无需网络。

### Phase 3：引入事件流、统计 reducer 和 repository

- 先使 `MetricsAccumulator` 通过适配器消费新事件，保持现有 summary schema。
- 将 request detail SQLite 写入从 `ModelBenchmark` 移到 sink。
- 新建 run/trial/session 表，为表结构增加 schema version。
- console reporter 从 reducer snapshot 取数，不在 executor 中计算。

完成标志：一段原始事件可在离线生成与在线一致的 summary。

### Phase 4：接管现有单轮调度

- 实现 `FixedInFlight`、`RequestRate`、`TimestampReplay`。
- 将 dynamic/static/cycle 翻译为策略和 trial config。
- 将 Sweep/SLA auto tuner 移到 application 层。
- 将数据选择从 Runner 移到 dataset selection plan。

完成标志：`DynamicRunner` 只是兼容 facade，不再自己执行 asyncio 和保存结果。

### Phase 5：实现会话状态机和真实回放

- 从 `per_user_replay` 的“组内串行”行为开始，转为 SessionLifecycle。
- 实现 Context/ThinkTime/ErrorPolicy。
- 实现 `FixedActiveSessions` 并增加 session 指标。
- 实现 `SessionRequestRate` 和 READY 队列指标。
- 将现有 `MultiTurnBenchmark` 配置翻译到新状态机，对实际输出替换历史 assistant 消息的行为使用 `AppendActualOutput` 显式表示。

完成标志：同一个 Trace 数据集可切换固定活跃会话和会话感知固定 RPS，无需更换数据加载器、HTTP client、统计和存储代码。

### Phase 6：报告查询化和退役旧实现

- Console/HTML/Excel/CSV 统一使用 ReportQueryService。
- MySQL 改为运行后 sink/sync use case。
- 在至少一个发布周期给旧 CLI/TOML 警告。
- 删除 `DynamicRunner`、`MultiTurnBenchmark`、`SaveResult` 内已经被新模块接管的逻辑。

## 11. 测试与架构约束

重构后测试应分层：

| 层级 | 重点 | 是否需要推理服务 |
|---|---|---|
| Domain unit | 会话状态转换、think time、retry、SLO | 否 |
| Scheduler deterministic | fake clock + seeded RNG 校验发送时间和顺序 | 否 |
| Protocol contract | 保存的 request/response/chunk fixture | 否 |
| Metrics golden | event JSONL -> request/session/trial summary | 否 |
| Repository contract | SQLite/MySQL adapter 共用契约 | 否/SQLite 否 |
| Integration | fake HTTP server 的 stream/error/timeout/cancel | 否 |
| End-to-end smoke | 小数据集连真实服务 | 是 |

建议加入依赖方向检查，例如 import-linter：

```text
domain must not import application, adapters, cli
application must not import adapters implementations
metrics must not import reports or persistence
scheduling must not import aiohttp, sqlite3, pandas, tqdm
```

对真实多轮回放的关键不变式：

1. 任一 session 同时最多一个 in-flight turn。
2. turn `n+1` 的 started 时间不早于 turn `n` completed + think time。
3. 固定活跃会话模式的 active session 不超过 N，稳态有足够 Trace 时应维持 N。
4. 会话感知固定 RPS 的 READY 队列空时不得发送非 READY turn。
5. 未满足的 send token 不能延迟累积并在之后 burst 补发。
6. 每个 Logical Request 只有一个逻辑终态；每个 Attempt 只有一个 attempt 终态。
7. 从同一事件流重算得到的结果必须确定且一致。

## 12. 已固定的架构决策

以下不再是待确认项，是实现和后续扩展必须遵守的契约：

1. Canonical workload model 使用 `RequestTemplate + ConversationTrace` 两种顶层结构。
2. SQLite 是本地 canonical result store；CSV/Excel/HTML 只是可重复执行的导出。
3. 持续时间使用 monotonic clock，wall clock 仅用于跨系统对齐。
4. 实际输出是否进入下一轮由显式 ContextPolicy 决定，真实历史回放默认
   `RecordedSnapshot`。
5. 会话优先使用 `conversation_id`；`token_name` 只是 fallback，必要时按 idle gap 切分。
6. 在线与离线统计共享同一公式和版本；原始/持久化事实可用于重算。
7. `time-replay` adapter 退役；数据 schema 与到达时间/选择/供给顺序正交。
8. retry 属于同一 Logical Request，复用 `request_id`，每次执行创建新 `attempt_id`。
9. headline total/throughput/goodput 按 Logical Request 计算；attempt/retry 和
   `attempt_send_rate` 独立报告。
10. reject 是 offered/rejected Logical Request，不是 HTTP failed；defer 非终态，Trial
    边界仍未准入的 deferred request 记为 expired。没有 request 可 admit 的 permit 是
    unmet permit，不伪造 request。
11. Run manifest 在执行前冻结；每次实际 export/sync 追加一条 Post-process Execution，
    失败和重试都保留，不能覆盖历史或改写 Run。
12. Hook/Plugin 只能绑定到已定义状态所有者、输入输出和 cardinality 的强类型 Slot；
    运行期只执行冻结的 ComponentGraph，不提供任意动态拦截器。

这些决定使新增数据集、协议、打流模式或报告格式落在各自 Slot 内，而不重写主流程。

## 13. 建议的第一个实施切片

第一个切片不应先改 CLI 或报告，而应端到端贯通一条最小新链路：

```text
openai-messages fixture
  -> RequestTemplate
  -> FixedInFlight policy
  -> OpenAI chat encoder + aiohttp transport + SSE decoder
  -> BenchmarkEvent
  -> request metrics reducer
  -> SQLite repository
  -> console summary
```

旧 `dynamic` CLI 可以通过 compatibility facade 调用它。这个切片能够一次验证领域模型、协议拆分、事件流、统计和持久化的边界；之后再增加 `RequestRate`、session state machine 和新报告，不需要推翻核心接口。
