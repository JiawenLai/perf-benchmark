# 数据处理、采样、打流与 Hook 设计

> 本文档说明设计空间和原则。第一阶段实际实现的受控 controller、数据快照和 hook 范围以 `bluemap/implementation_blueprint.md` 为准。

## 1. 设计结论

最合适的不是“全部写死在 Runner”，也不是“全部变成通用 hook”，而是一个混合设计：

1. **数据处理用有类型的 stage pipeline**：每一阶段有明确输入和输出。
2. **采样用 Selector + Orderer**：“选哪些”和“以什么顺序供给运行时”分开。
3. **打流用会话状态机 + 可组合策略**：会话准入、请求就绪、发送节拍、READY 选择和 in-flight 保护是不同策略点。
4. **事件流用于记录事实和扩展旁路消费者**：指标、持久化、进度、trace 可动态注册。
5. **改变核心语义的能力用 policy/plugin，不用无类型 hook**：新负载模型、会话切分、think time 都应实现对应端口。

简单说：**固定主流程提供分类 Hook Slot；pipeline 负责变换数据，policy 负责做决策，
event subscriber 负责观察结果，middleware 负责包装一次请求。Plugin 是绑定到 Slot
的实现，不代表所有扩展共用一种回调签名。**

## 2. 先纠正四个容易混淆的概念

| 操作 | 本质 | 应在哪一层 |
|---|---|---|
| 按用户/会话分组 | 将请求记录构造成有语义的 Trace | 数据规范化的 `TraceBuilder` |
| 组内按时间排序 | 保证会话因果顺序 | `TraceBuilder` 的不变式 |
| 随机选 N 个会话 | 从数据集选择测试子集 | `Selector[ConversationTrace]` |
| 按原始时间发送 | 运行时决定请求 due time | `ArrivalPolicy` / scheduler |

因此：

- “按用户分组”本身不是采样。
- “时间回放”本身不是采样。
- “随机采样后按时间排序”是 Selector 和 Orderer 的组合。
- “每个用户最多选 10 条”才是按用户的采样策略。

这个语义分离非常重要。如果把分组、采样和发送时间都塞进 `sample_requests()`，数据处理就会开始依赖 event loop 和负载参数。

## 3. 总体分层

```mermaid
flowchart LR
    subgraph OFFLINE[数据平面: 压测前]
      A[Source] --> B[Reader]
      B --> C[Normalizer]
      C --> D[WorkloadBuilder]
      D --> E[Validator & Profiler]
      E --> F[Selector]
      F --> G[Orderer]
      G --> H[DatasetSnapshot]
    end

    subgraph RUNTIME[控制平面: 压测中]
      H --> I[AdmissionPolicy]
      I --> J[Lifecycle / Readiness]
      J --> K[ArrivalPolicy]
      K --> L[DispatchPolicy]
      L --> M[InFlightLimiter]
      M --> N[RequestExecutor]
    end

    subgraph OBSERVE[观测平面]
      N --> O[Typed Events]
      O --> P[Metrics]
      O --> Q[Persistence]
      O --> R[Progress]
      O --> S[Tracing]
    end
```

三个平面的依赖规则：

- 数据平面不依赖 aiohttp、event loop 和运行时会话状态。
- 控制平面只消费已归一化的 immutable snapshot，不再读取原始 JSON/Excel。
- 观测平面不能反向改变 scheduler 状态；需要控制停止时，由显式 `StopPolicy` 消费 metrics snapshot 并返回命令。

### 3.1 一条固定主线

系统应只有一条顶层主线，不再由 dynamic/multi-turn/static 各自拥有一条完整流程：

```mermaid
flowchart LR
    A[Resolve effective config] --> B[Build component graph]
    B --> C[Prepare dataset snapshot]
    C --> D[Select workload]
    D --> E[Create run / trials]
    E --> F[Warmup phase]
    F --> G[Steady scheduling phase]
    G --> H[Drain phase]
    H --> I[Finalize metrics]
    I --> J[Commit results]
    J --> K[Render / export]
```

这条主线只负责阶段顺序、资源生命周期、错误边界和结果一致性，不实现任何具体数据格式、打流算法、HTTP 协议或报告样式。

可用一个很薄的 application service 表达：

```python
class RunBenchmark:
    async def execute(self, config: EffectiveConfig) -> RunResult:
        components = self.component_factory.build(config)
        snapshot = components.dataset_pipeline.prepare(config.dataset)
        selection = components.selector.select(snapshot, config.selection)

        run = await components.repository.begin_run(config, snapshot, selection)
        try:
            for trial_plan in components.sweep.plan(selection, config):
                await self.run_trial.execute(run, trial_plan, components)
            return await components.repository.complete_run(run.id)
        except BaseException as exc:
            await components.repository.fail_run(run.id, exc)
            raise
        finally:
            await components.close()
```

`RunTrial` 同样保持固定骨架：

```python
class RunTrial:
    async def execute(self, run, plan, components) -> TrialResult:
        trial = await components.repository.begin_trial(run.id, plan)
        await components.phases.warmup(trial, plan)
        await components.scheduler.run(trial, plan.workload)
        await components.scheduler.drain(trial, plan.drain_policy)
        summary = await components.metrics.finalize(trial.id)
        await components.repository.complete_trial(trial.id, summary)
        return summary
```

这不是让 `RunBenchmark` 直接 new 具体类。`component_factory` 是 composition root，它根据配置从分类 registry 组装具体插件，并在 run 开始前校验和冻结组件图。

### 3.2 主线上的七类插槽

```mermaid
flowchart LR
    A[Dataset source] -->|1. reader/adapter/transforms/builder| B[Snapshot]
    B -->|2. selector/orderer| C[Selection]
    C -->|3. workload controller/policies| D[Scheduler]
    D -->|4. protocol/middleware| E[Inference client]
    E -->|5. stream observers| F[Typed request facts]
    F -->|6. immutable events| G[Subscribers/repository]
    G -->|7. post-run| H[Sinks/reporters/exporters]
```

| 插槽 | 适合放入的变化 | 约束 |
|---|---|---|
| Typed dataset stages | 读取、脱敏、过滤、字段归一、分组、会话切分 | format 与 adapter 正交；有明确 input/output，产生 manifest |
| Selector/Orderer | 顺序、随机、分层、用户配额采样 | 不改会话内 turn 顺序 |
| Scheduling policies | 闭环并发、固定 RPS、历史回放、active sessions、think time | 只返回命令，不直接改 runtime state |
| Request middleware | header、超时、重试、签名、特定 payload 修饰 | 顺序固定，每 attempt 可观测 |
| Stream observers | first-output、chunk、token、连接进度 | 不阻塞网络读循环，不直接修改 runtime state |
| Event subscribers | metrics、SQLite/MySQL、进度、日志、tracing | 事件 immutable，不改变核心状态 |
| Post-run plugins | outbox sink、报告 query、HTML/CSV/XLSX exporter | 只消费已提交事实；失败不篡改 benchmark 结果 |

这就是“主线流程 + hook/插件插入”，但 hook 不是一种统一形状。每个插槽都有自己的类型、生命周期、错误策略和性能约束。

还要明确：Phase 是主流程阶段，State 是领域对象状态，Slot 是允许扩展的契约点，Plugin
是 Slot 的实现，Command 是请求改变状态的提案，Event 是改变成功后的事实。不能把这六者
都叫 hook，否则配置、执行和追溯会再次混在一起。

## 4. 数据处理层

### 4.1 Stage 类型

数据处理不要使用统一的 `hook(context: dict) -> dict`。建议使用有类型的阶段接口：

```python
class DatasetReader(Protocol[RawT]):
    def read(self, source: DatasetSource) -> Iterable[RawT]: ...

class RecordAdapter(Protocol[RawT]):
    def normalize(self, record: RawT) -> NormalizedRequest | RejectedRecord: ...

class WorkloadBuilder(Protocol):
    def build(
        self, records: Iterable[NormalizedRequest]
    ) -> Iterable[WorkloadUnit]: ...

class DatasetValidator(Protocol):
    def validate(self, dataset: WorkloadDataset) -> ValidationReport: ...

class DatasetProfiler(Protocol):
    def profile(self, dataset: WorkloadDataset) -> DatasetProfile: ...
```

`WorkloadUnit` 是可辨别联合：

```python
WorkloadUnit = IndependentRequest | ConversationTrace
```

配置层只表达物理载体和记录语义：

```toml
[dataset]
path = "data/requests"
format = "auto"
adapter = "openai-messages"
```

`format` 选择 Reader，普通文件/目录可严格自动推导；`adapter` 选择 RecordAdapter，
不得从首条内容猜测。`openai-messages` 可以由 directory、JSON、JSONL 等不同 Reader
提供 RawRecord。Adapter 输出 `NormalizedRequest(ModelInput)`，不绑定 OpenAI、MindIE、
KTS 或 Mistral 等 HTTP protocol。开源数据集格式各自注册 adapter；共享字段 mapper
只是 adapter 的内部实现，不再增加一层公开 recipe。

Builder 根据 workload 需要的 unit capability 装配：请求 workload 构造
`IndependentRequest`，会话 workload 构造 `ConversationTrace`。若同一 adapter 缺少
会话所需的 conversation/time 字段，必须在 prepare 前失败，不能静默猜测或降级。

读取、规范化、构建 workload 要分开：

- Reader 只解决 JSON/JSONL/Parquet/Excel/directory 等物理格式。
- Normalizer 解决原始字段到 `NormalizedRequest`。
- WorkloadBuilder 决定这些 record 是独立 request 还是 conversation trace。

这样同一个 OpenAI log normalizer 可以配置 `IndependentRequestBuilder` 用于单请求回放，或配置 `GroupedTraceBuilder` 用于真实多轮回放。

### 4.2 分组、排序和会话切分

这三个操作属于 `GroupedTraceBuilder`：

```python
class GroupKeyPolicy(Protocol):
    def key_of(self, record: NormalizedRequest) -> str: ...

class SessionizationPolicy(Protocol):
    def split(
        self, group_key: str, ordered: Sequence[NormalizedRequest]
    ) -> Iterable[Sequence[NormalizedRequest]]: ...

class TurnOrderPolicy(Protocol):
    def key_of(self, record: NormalizedRequest) -> tuple: ...

class GroupedTraceBuilder:
    def __init__(
        self,
        group_key: GroupKeyPolicy,
        order: TurnOrderPolicy,
        sessionization: SessionizationPolicy,
    ): ...
```

可组合的内建实现：

```text
GroupKeyPolicy:
  ConversationId
  UserKey(token_name)
  CompositeKey(tenant, user, conversation)

TurnOrderPolicy:
  CreatedThenRequestId
  ClientTimestampThenSequence

SessionizationPolicy:
  ExistingConversationId
  IdleGap(seconds=1800)
  SingleContinuousUserFlow
```

组内排序是建造 Trace 的正确性不变式，不允许后续 sampler 打乱 turn。若时间精度不足、键缺失或会话内请求重叠，builder 应输出 `DatasetIssue`，根据配置 reject/warn/quarantine，不静默猜测。

### 4.3 数据处理 Pipeline

pipeline 本身可配置，但 stage 顺序必须在运行前解析并冻结：

```toml
[dataset]
path = "data/openai-messages.jsonl"
format = "auto"
adapter = "openai-messages"

[dataset.conversation]
group_key = "conversation-id-or-token-name"
turn_order = "created-request-id"
sessionization = "idle-gap"
idle_gap_s = 1800

[dataset.validation]
on_missing_group_key = "reject"
on_time_collision = "warn"
on_overlap = "quarantine"
```

每个 stage 产生一个 manifest：名称、版本、配置、输入数、输出数、reject 数和数据 hash。这些 manifest 进入 run metadata，保证同一测试可复现。

## 5. 采样层

### 5.1 Selector 与 Orderer 分开

```python
class Selector(Protocol[T]):
    def select(
        self, items: Sequence[T], context: SelectionContext
    ) -> SelectionResult[T]: ...

class Orderer(Protocol[T]):
    def order(
        self, items: Sequence[T], context: OrderingContext
    ) -> Sequence[T]: ...
```

`SelectionResult` 不只返回 items，还应返回 selection manifest：总数、选中数、seed、分层键、重复/放回规则和选中 ID hash。

建议的 Selector：

| Selector | 语义 |
|---|---|
| `TakeFirst(n)` | 从已定序集合取前 N 个 |
| `RandomWithoutReplacement(n, seed)` | 随机不放回 |
| `RandomWithReplacement(n, seed)` | 循环/长稳压场景 |
| `Stratified(fields, quotas)` | 按 token 长度、轮数、模型等分层 |
| `PerGroupQuota(key, n)` | 每用户/租户最多选 N 个 unit |
| `TimeWindow(start, end)` | 选历史时间窗口 |
| `Reservoir(n, seed)` | 对大型/流式数据作有界内存采样 |

建议的 Orderer：

```text
SourceOrder
SessionStartTime
RandomOrder(seed)
LengthAscending / LengthBucketed
StableIdOrder
```

两者的组合例子：

- 顺序取前 1000 条：`TakeFirst(1000) + SourceOrder`。
- 随机选 1000 个会话，但按历史启动顺序回放：`RandomWithoutReplacement + SessionStartTime`。
- 每用户最多 10 个会话，再全局随机：`PerGroupQuota + RandomOrder`。
- 保持 P50/P90/P99 长度和轮数分布：`Stratified + StableIdOrder`。

### 5.2 采样的输入单位必须明确

Selector 应通过泛型或 capability 明确作用对象：

```text
Selector[IndependentRequest]
Selector[ConversationTrace]
Selector[Turn]  # 仅用于特殊数据分析，不用于会话回放
```

对多轮回放默认只允许在 `ConversationTrace` 级采样。如果对 turn 单独采样，必须经由新的 workload builder 重建输入上下文，否则会破坏会话语义。

## 6. 打流和运行时调度

### 6.1 不要用一个 `LoadPattern` 包含全部逻辑

一个完整 workload 由下列策略组合：

```python
@dataclass(frozen=True)
class WorkloadPlan:
    admission: AdmissionPolicy
    readiness: ReadinessPolicy
    arrival: ArrivalPolicy
    dispatch: DispatchPolicy
    in_flight: InFlightPolicy
    stop: StopPolicy
```

| Policy | 回答的问题 |
|---|---|
| `AdmissionPolicy` | 什么时候引入新 request/session？ |
| `ReadinessPolicy` | session 的下一 turn 什么时候 READY？ |
| `ArrivalPolicy` | 什么时候产生一个发送许可/due item？ |
| `DispatchPolicy` | 多个 READY item 中选谁？ |
| `InFlightPolicy` | 最多允许多少请求同时执行？ |
| `StopPolicy` | 何时停止准入，何时 drain/abort？ |

`ReadinessPolicy` 在多轮场景内部使用：

```python
class ThinkTimePolicy(Protocol):
    def delay_after(
        self, turn: Turn, result: RequestResult, session: SessionState
    ) -> timedelta: ...

class ContextPolicy(Protocol):
    def build_next_input(
        self, trace: ConversationTrace, state: SessionState
    ) -> ModelInput: ...

class ErrorPolicy(Protocol):
    def on_error(
        self, error: RequestError, state: SessionState
    ) -> SessionAction: ...
```

### 6.2 常见打流模式是策略组合

| 模式 | Admission | Readiness | Arrival | Dispatch | In-flight |
|---|---|---|---|---|---|
| 闭环固定请求并发 N | KeepReady | Always | OnSlotAvailable | FIFO | Limit(N) |
| 开环固定 RPS | KeepReady | Always | Rate(R, distribution) | FIFO | SafetyLimit(M) |
| 独立请求时间回放 | AdmitByTrace | Always | HistoricalDueTime | EarliestDue | SafetyLimit(M) |
| 闭环固定活跃会话 N | MaintainSessions(N) | ThinkTime | ImmediateWhenReady | RoundRobin/FIFO | SafetyLimit(M) |
| 会话感知固定 RPS | Demand/SessionArrival | ThinkTime | Rate(R) | ReadySessionPolicy | SafetyLimit(M) |
| 真实会话节拍回放 | HistoricalSessionStart | HistoricalGap | HistoricalDueTime | EarliestDue | SafetyLimit(M) |

这种组合比继承 `ClosedLoopRunner/OpenLoopRunner/ReplayRunner` 更灵活，但不应开放任意策略组合。配置验证必须拒绝语义冲突，例如：

- `MaintainSessions(N)` 只能用于 `ConversationTrace`。
- `HistoricalDueTime` 需要数据包含有效时间。
- 会话内不能使用 `Always` 绕过上一 turn 完成事件。
- 全局固定 RPS 只能有一个中央 `ArrivalPolicy`，不能每 worker 各产生 RPS。

### 6.3 Arrival 分布与时间回放

```python
class ArrivalPolicy(Protocol):
    def next_due(self, now: Instant, state: RuntimeState) -> ArrivalDecision: ...
    def on_dispatched(self, event: RequestDispatched) -> None: ...
```

内建实现：

```text
Immediate
DeterministicRate(rps)
PoissonRate(rps, seed)
GammaRate(rps, burstiness, seed)
HistoricalDueTime(scale=1.0, origin=first_record)
PiecewiseRate(schedule=[...])
```

`HistoricalDueTime` 使用原始绝对时间投影出相对 due time，不使用 `sleep(interval)` 逐次累积，避免调度延迟不断漂移。

对固定 RPS，如果到期时无 READY item，应发布 `SendPermitUnmet`，当次 permit 过期，不积累 debt 后 burst 补发。

### 6.4 Admission 与 Dispatch 不是同一件事

会话回放需要两个队列：

```text
pending_traces: 尚未启动的会话
ready_items:    已允许发送的首轮或后续轮
```

- 一个 pending trace 只有在首轮被 dispatch 时才发布 `SessionStarted`并计入 active sessions/session arrival rate。
- THINKING session 已 active 但不在 ready queue。
- IN_FLIGHT session 已 active，且不允许第二个 ready turn。
- FINISHED/FAILED session 释放 active slot。

对“会话感知固定 RPS”，AdmissionPolicy 还需要决定发送 permit 到来时，是否允许新 trace 首轮与已 active session 的 READY turn 竞争。可以提供：

```text
ExistingFirst
NewSessionFirst
Weighted(existing=0.8, new=0.2)
TargetSessionArrivalRate(lambda)
```

这个策略会改变 session arrival rate、active sessions、KV cache 压力和完成率，必须进入 effective config 和报告，不能作为隐藏 hook。

### 6.5 Scheduler 使用命令，不让 hook 直接改状态

核心 scheduler 只处理少量显式命令：

```text
AdmitSession
MakeReady
DispatchRequest
ScheduleTimer
CompleteRequest
FailRequest
FinishSession
StopAdmission
DrainTrial
AbortTrial
```

policy 读取 immutable `RuntimeSnapshot` 并返回命令，scheduler 统一校验不变式后修改状态。不让 hook 拿到 `active_sessions`/`ready_queue` 的可变引用，否则无法证明会话内串行、无法重现，也很难定位并发错误。

### 6.6 Request 状态和阶段绑定

请求不是只有“前/中/后”三个模糊回调点，而是显式状态机：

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

阶段绑定规则：

| 阶段 | 扩展类型 | 允许行为 |
|---|---|---|
| READY | AdmissionPolicy | 返回 Admit、Defer 或 Reject command |
| ADMITTED | ArrivalPolicy | 生成绝对 due time/permit |
| SCHEDULED | DispatchPolicy | 从 immutable ready snapshot 选择 item |
| request attempt 前 | RequestMiddleware，可多个 | 按冻结顺序包装 handler |
| IN_FLIGHT/STREAMING | ResponseObserver，可多个 | 观察 first-output/chunk/token，不修改 scheduler state |
| terminal | ErrorPolicy/StopPolicy | 返回 retry、end-session、drain、abort 等受控 command |
| command apply 后 | EventSubscriber，可多个 | 消费 immutable fact |

AdmissionPolicy 的延时必须返回带绝对 monotonic due time 和 reason 的 `Defer`；拒绝必须
产生 `RequestRejected` 终态事实。任何 Plugin 都不能直接获得 mutable queue/session map。
`RequestRejected` 是否计入失败率、请求总数和结果表属于指标/持久化契约，必须单独明确，
不能由 AdmissionPolicy 自行决定。

## 7. 事件流和 Hook

### 7.1 事件是事实，不是万能回调点

建议的事件层次：

```text
Dataset events:
  DatasetStageStarted, RecordRejected, TraceBuilt, DatasetSnapshotCreated

Trial events:
  TrialStarted, PhaseChanged, AdmissionStopped, TrialDraining, TrialCompleted

Session events:
  SessionStarted, SessionThinking, SessionReady, SessionCompleted, SessionFailed

Request events:
  RequestScheduled, RequestStarted, FirstOutputReceived,
  RequestCompleted, RequestFailed, RequestCancelled

Scheduler events:
  SendPermitCreated, SendPermitUnmet, QueueDepthSampled, ClientLagSampled
```

事件在状态转换成功后发布，是已发生的 immutable fact。subscriber 不能通过修改 event 来改变核心流程。

### 7.2 哪些适合做动态 Hook

| 需求 | 扩展方式 | 是否可动态注册 |
|---|---|---|
| 新指标 | `EventSubscriber` / reducer | 是 |
| SQLite/MySQL/JSONL 保存 | `EventSubscriber` / repository sink | 是 |
| 进度条、日志、OpenTelemetry | best-effort subscriber | 是 |
| 数据画像 | dataset stage observer | 是 |
| 请求加 trace header | typed request middleware | 是 |
| 重试、熔断 | typed executor middleware / ErrorPolicy | 是，但契约严格 |
| 新数据格式 | `DatasetReader/Normalizer` plugin | 是 |
| 新采样算法 | `Selector` plugin | 是 |
| 新打流模型 | policy plugin 或受校验的 policy composition | 是 |
| 直接修改 ready queue/session state | 禁止通用 hook，必须通过 policy + command | 否 |

因此“后续只需要改 hook”应该改成：**后续大多数扩展只需新增一个对应类型的 plugin/policy/subscriber，而不修改核心 scheduler。**

### 7.3 为什么不建议所有阶段都用通用 Hook

一个类似下面的接口表面上很灵活：

```python
async def hook(stage: str, context: dict) -> dict: ...
```

但在压测引擎里会产生严重问题：

- stage 之间没有静态类型契约。
- hook 顺序改变结果，但依赖关系隐藏。
- 多个 hook 可以同时修改同一状态。
- 异常、超时、重试和回滚语义不清晰。
- hook 在发送热路径上可以无意中引入 I/O，污染测量。
- 无法证明会话状态机的不变式。
- 同一配置若没有记录 hook 版本和顺序，不可重现。

通用 hook 适合的范围是观测和有限的 request middleware，不是核心状态决策。

### 7.4 Subscriber 类型和故障策略

```python
class EventSubscriber(Protocol):
    name: str
    delivery: DeliveryMode
    criticality: Criticality

    async def handle(self, event: BenchmarkEvent) -> None: ...
```

| Subscriber | Delivery | 队列满/失败行为 |
|---|---|---|
| Metrics reducer | ordered, at-least-once/idempotent | backpressure；失败则 trial 失败 |
| Local result sink | ordered, batched | backpressure；持久失败则 trial 标记 incomplete |
| Remote MySQL sink | async/batched | 本地 outbox，不阻塞请求 |
| Progress | latest/coalesced | 可丢弃中间快照 |
| Debug trace | best effort or explicit strict mode | 记录 dropped count |

不建议 subscriber 共用一个队列；慢 MySQL 不应拖住 metrics，进度条也不应造成 request result 丢失。

### 7.5 请求 Middleware

对一次请求的可控扩展用 middleware，而不是 before/after hook 字符串：

```python
class RequestMiddleware(Protocol):
    async def __call__(
        self, spec: RequestSpec, next: RequestHandler
    ) -> RequestResult: ...
```

可用于：

- 注入 request/trace header。
- 请求级 timeout。
- 按明确 RetryPolicy 重试。
- 限制 payload 或实现特定网关签名。

中间件顺序在启动时固定并记入 effective config。重试 middleware 必须为每次 attempt 发布独立 attempt event，不能把多次网络请求伪装成一次。

## 8. 注册与插件发现

### 8.1 分类 Registry，不要一个全局 Registry

```python
registries.dataset_readers.register("jsonl", JsonlReaderFactory)
registries.record_adapters.register("openai-messages", OpenAIMessagesAdapterFactory)
registries.workload_builders.register("grouped-trace", GroupedTraceBuilderFactory)
registries.selectors.register("stratified", StratifiedSelectorFactory)
registries.arrival_policies.register("poisson", PoissonArrivalFactory)
registries.subscribers.register("sqlite", SqliteSinkFactory)
```

每类 registry 有自己的 factory protocol 和配置 schema，不会把 DatasetReader 错注册为 ArrivalPolicy。

项目内插件允许使用分类装饰器保持开发体验：

```python
@registries.record_adapters.register(
    "my-adapter", version="1", output_kinds={"chat"}
)
def build_my_adapter(config: MyAdapterConfig) -> RecordAdapter:
    return MyAdapter(config)
```

但 builtin 模块由 `load_builtin_plugins()` 明确导入，不能依赖测试或 CLI 恰好 import
某模块产生注册副作用。装饰器注册的是 factory metadata，不在 import 时创建资源。

### 8.2 启动时解析，Run 期间冻结

插件生命周期：

```text
discover -> register factories -> freeze plugin catalog
-> resolve static config -> validate capabilities -> build preparation graph
-> prepare -> Selection -> exact allocation -> target preflight
-> build truthful Run graph -> record manifest -> freeze Run ComponentGraph -> run
```

不允许在 trial 运行中动态替换 scheduler policy 或改变 hook 顺序。“动态注册”应指启动时按配置装配，不是运行中随意变更。

内建插件可用显式 mapping；第三方插件可用 Python entry points。不建议仅依赖 import-time decorator 的全局副作用，否则打包、测试和插件缺失时很难诊断。

### 8.3 Capability 校验

每个插件声明 capability：

```text
input kinds: independent_request, conversation_trace
protocols: chat, embeddings, rerank, audio
timing fields: created_at, completed_at, replay_offset
streaming: required, optional, unsupported
state: stateless, per-request, per-session
```

组装时校验：

- `RecordedCompletionGap` 需要 completed_at。
- `FixedActiveSessions` 需要 conversation_trace。
- OpenAI embeddings encoder 只接受 EmbeddingInput。
- TTFT reducer 需要 streaming first-output event，非流式时标记 unavailable。

错误在正式压测前暴露，不在发送到第 1000 个请求时才报 `AttributeError`。

## 9. 推荐的配置表达

### 9.1 按用户分组、随机采样、固定活跃会话

```toml
[dataset]
path = "data/openai-messages.jsonl"
format = "auto"
adapter = "openai-messages"

[dataset.conversation]
group_key = "conversation-id-or-token-name"
turn_order = "created-request-id"
sessionization = "idle-gap"
idle_gap_s = 1800

[selection]
selector = "random-without-replacement"
count = 10000
seed = 2024
orderer = "session-start-time"

[workload]
kind = "fixed-active-sessions"
active_sessions = 100
max_in_flight_requests = 256

[session]
think_time = "fixed"
think_time_s = 2.0
context = "recorded-snapshot"
on_error = "end-session"
```

### 9.2 同一数据子集切换为会话感知固定 RPS

```toml
[workload]
kind = "session-request-rate"
request_rate = 20.0
arrival = "poisson"
max_active_sessions = 1000
max_in_flight_requests = 256
ready_dispatch = "round-robin"
admission = "weighted"
existing_session_weight = 0.8
new_session_weight = 0.2

[session]
think_time = "recorded-completion-gap"
context = "recorded-snapshot"
on_error = "end-session"
```

数据 pipeline 和 selection 都不改，只替换 workload plan。这才是层次抽象成功的判断标准。

## 10. 与当前代码的对应关系

| 当前行为 | 新层次 | 备注 |
|---|---|---|
| `DataLoaderBase.load_*` | DatasetReader | 物理读取可保留 |
| 各 loader 中的字段转换 | RecordAdapter | 不再返回多态 prompt；公开配置不再增加 recipe |
| `openai_messages` 的 mode 分支 | WorkloadBuilder | independent/trace 由 workload capability 决定 |
| `DynamicRunner._run_user_replay` 的 group/sort | GroupedTraceBuilder | 移到压测前，产生 manifest |
| `sample_requests(shuffle=...)` | Selector + Orderer | 选择与顺序分开 |
| `controller.get_request` | ArrivalPolicy | gamma/poisson/timestamp 拆为实现 |
| `asyncio.Semaphore` | InFlightPolicy/runtime guard | 不代表 active sessions |
| `benchmark_user_replay` | SessionLifecycle + policies | 增加 think time/admission/metrics |
| multi-turn client 各自 sleep | 中央 ArrivalPolicy | 保证全局 RPS 语义 |
| `MetricsAccumulator.feed` | critical EventSubscriber/reducer | 与请求执行解耦 |
| request SQLite batch | critical persistence subscriber | executor 不再建表 |

## 11. 实施顺序

1. 先定义 `NormalizedRequest`、`IndependentRequest`、`ConversationTrace`、`Turn` 和 dataset manifest。
2. 将 `openai-messages` 拆成通用 Reader/RecordAdapter/两个 WorkloadBuilder，用现有 loader 测试做对照。
3. 实现 Selector/Orderer 及 selection manifest，把 shuffle/offset/num_prompts 从 Runner 移出。
4. 建立会话状态机，使用 fake clock 验证会话内串行和 think time。
5. 实现 FixedInFlight 和 Rate ArrivalPolicy，再实现 FixedActiveSessions 和 SessionRequestRate。
6. 引入分类 registry 和冻结 ComponentGraph；reader/adapter/selector/controller/protocol/
   subscriber/sink/exporter 都从同一 composition root 解析并记录 plugin manifest。

不要先写一个大型 HookManager 再寻找使用场景。先建立上述有类型端口，只把确实需要多路旁路消费的事实发布为事件。

## 12. 最终判断

相比“全部用 hook”，推荐这个设计：

```text
Typed data stages
  + Typed selection strategies
  + State machine and typed scheduling policies
  + Typed request middleware
  + Immutable event stream and dynamic subscribers
  + Category-specific plugin registries
```

它保留了 hook/plugin 的扩展性，同时保住压测工具最关键的三件事：负载语义可证明、测试可重现、热路径开销可控。
