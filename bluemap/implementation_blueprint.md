# perf-benchmark 重构实施蓝图

## 1. 文档地位

本文档是重构的**规范性施工蓝图**。

- `architecture_refactoring_proposal.md` 说明为什么要分层。
- `dataset_sampling_scheduling_design.md` 说明数据、采样、调度和 hook 的可选设计空间。
- **本文档固定 canonical 目标结构、接口、默认语义、迁移顺序和验收门禁。**
- 当前实现完成度和已知偏差见 `implementation_alignment_review.md`。

若其他设计文档与本蓝图冲突，以本蓝图为准。

## 2. 上一版设计还缺什么

上一版设计没有达到直接实施程度，主要原因是：

1. **目录和端口过多**：在还没有第一条新链路时就列出了大量 port/adapter/policy，容易变成搬运代码。
2. **列了选项，没有做决策**：例如 think time、新会话准入、事件交付和数据规模都保留多个方案。
3. **接口仍是概念草图**：没有精确到方法、输入输出和异常契约。
4. **没有讲清旧语义怎样保留**：特别是 `per_user_replay` 和 multi-turn 当前都不是真正的全局固定 RPS。
5. **没有可审查的完成定义**：“拆出 scheduler”不足以证明没有改变性能测试语义。

本蓝图针对这五点做收敛。

## 3. 已固定的架构决策

### D1：保持模块化单体

不拆微服务，不引入消息中间件。一个 Python 进程首先完成调度、HTTP 执行、统计和本地持久化。

### D2：保持七个责任清晰的顶层模块

```text
perf_benchmark/
  config/       # effective config + legacy translation
  core/         # pure domain models and events
  application/  # use-case orchestration and the only composition root
  datasets/     # read, normalize, build, select
  engine/       # scheduler, session state, request execution
  protocols/    # protocol/diagnostics encoder/parser + HTTP client
  results/      # metrics, repository, console/export query
```

`application/` 可按 run、warmup、sweep、tokenizer 和数据 profile 等用例拆分，但它仍是
唯一 composition root；其他层不得自行组装跨层依赖。

### D3：数据处理必须是外存友好的有界管线

不使用内存型 `tuple[WorkloadUnit, ...]`。第一阶段就引入本地磁盘型 `WorkloadStore`，默认使用独立 SQLite 工作库：

```text
streaming reader
-> streaming normalizer/transforms
-> batched staging writes
-> external grouping/sort/sessionization
-> disk-backed workload units
-> disk-backed selection
-> bounded prefetch cursor
-> scheduler
```

任何阶段的内存占用只允许与 ingest batch、采样算法有界状态、prefetch bytes、active sessions 和 in-flight requests 相关，不得与数据集总条数线性增长。

第一阶段仍不做分布式 dataset service，但“数据大于内存”是必须支持的基本能力，不再作为未来优化。

### D4：分组和会话切分属于数据构建，不属于采样

```text
Raw record -> NormalizedRequest -> WorkloadBuilder -> WorkloadUnit
```

- 单请求模式使用 `IndependentRequestBuilder`。
- 会话模式使用 `ConversationTraceBuilder`。
- `ConversationTraceBuilder` 内部完成 group key、稳定排序和 idle-gap 切分。

### D5：采样固定为 Selector + Orderer

- Selector 决定选中哪些 workload unit。
- Orderer 决定选中 unit 的供给顺序。
- 任何 Orderer 都不允许改变 `ConversationTrace.turns` 内部顺序。

### D6：时间回放属于 scheduler

数据层只保存 historical timestamp/replay offset，不 sleep。`HistoricalArrival` 在运行时把历史时间投影到 monotonic due time。

### D7：事件流记录事实，不驱动核心决策

- scheduler/state machine 是运行时状态的唯一写入者。
- policy 读取 snapshot 并返回 command。
- event 在 command 成功 apply 后发布。
- subscriber 不能修改 scheduler state。

### D8：扩展点使用分类、强类型 Hook Slot

这里的 Hook Slot 是固定主流程中的强类型插槽，Plugin 是绑定到插槽的实现；
不是所有扩展都使用同一个回调签名。第一阶段及后续实现统一保留以下类别：

1. 数据阶段：`DatasetReader`、`RecordAdapter`、`DatasetTransform`、
   `WorkloadBuilder`。校验和 profile 目前是 pipeline 的固定步骤；只有出现独立
   可替换实现时，才再提升为 `DatasetValidator`/`DatasetProfiler` Slot；
2. 选择阶段：`Selector`、`Orderer`；
3. 调度阶段：受控 `WorkloadController` 及其内部的 admission、arrival、
   dispatch、in-flight、error、stop policy；
4. 请求阶段：`ProtocolClient`、`RequestMiddleware`、`ResponseObserver`；
5. 观测阶段：强类型 `ServerDiagnosticCollector` 和消费 immutable fact 的
   `EventSubscriber`；
6. 运行后阶段：`ResultSink`、`Reporter`、`Exporter`。

Reader、Adapter、Builder、Selector、Orderer、Controller 和 ProtocolClient
通常各绑定一个实现；Transform、Middleware、Observer、Server Diagnostic、Subscriber、
Sink 和 Exporter 可以按冻结顺序绑定多个实现。

不实现通用 `HookManager.emit(stage: str, mutable_context: dict)`。会改变核心状态的
Plugin 只能读取 immutable snapshot 并返回受控 decision/command；subscriber 不能
反向修改 scheduler 状态。

Hook Slot 是架构契约点，不要求每个普通函数都改造成回调或 Registry。固定阶段和状态转换
保留在主流程；只有确实存在替换、多绑定或独立演进需求的行为才暴露 Slot。Repository
负责定义唯一事实语义，不作为可竞争覆盖的多绑定 Hook；额外同步、展示和导出由
Subscriber、Sink、Reporter、Exporter 扩展。

### D9：所有请求类型统一使用 `ModelInput` capability

chat、completion、embedding、rerank、audio 和 multimodal 使用可辨别的统一输入模型。
Dataset adapter 只声明产生哪些 input kind，protocol 只声明接受哪些 input kind，两者在
Run 前做 capability 覆盖校验：本次 adapter 可能产生的 kind 必须是 protocol
可接受 kind 的子集。交集非空只对单输出 adapter 充分，不能用于多输出 adapter。

### D10：SQLite 是唯一本地事实库

- CSV/Excel/HTML 都从 repository query model 导出。
- MySQL 是运行后 sync/outbox consumer，不在 HTTP 热路径上。
- 第一阶段不实现完整 event sourcing，保存 run/trial/request/session 事实和请求 token timing。

### D11：真实会话的 context 默认为 recorded snapshot

`RecordedContext` 是性能对比的默认且不可被数据集隐式改变。`AppendActualOutput` 是显式选项，用于 Agent/内容闭环。

### D12：会话 think time 必须显式配置

会话 workload 不提供隐式 think-time 默认值：

- 有 `response_completed_at` 时可选 `recorded-completion-gap`。
- 无完成时间时必须显式选 `zero`、`fixed`、`distribution` 或 `arrival-gap-approximation`。
- effective config 和报告必须记录选择。

### D13：会话感知固定 RPS 必须显式配置新会话准入

不设置一个隐式的“旧会话优先”或“新会话优先”。必须三选一：

```text
fixed-session-arrival-rate
historical-session-arrival
weighted-ready-vs-new
```

这个选择直接改变 session arrival rate 和 KV cache 压力，安静地使用默认值比配置繁琐更危险。

### D14：单请求与会话负载共用一条运行时主线

`fixed-active-sessions` 和 `session-request-rate` 使用显式 session lifecycle、think time、
context 和 admission policy。旧 multi-turn/per-user replay 只保留配置转译边界，不保留第二条
HTTP、指标或持久化主线。旧语义必须通过 fake clock 和行为对照测试迁移。

### D15：插件只在 Run 启动前注册和冻结

需要分开三个可追溯对象：启动 bootstrap/discovery 完成后冻结 Plugin catalog；target I/O 前
冻结实际用于 prepared dataset/Selection/allocation 的 preparation bindings；model discovery 后
构建并冻结本次 Run 的 ComponentGraph。若 auto tokenizer 只在 allocation 后解析，resolved
identity 进入 effective config，但 ComponentGraph 的 dataset binding 必须保留 preparation 时
实际使用的配置。存在多个 Selection 分支时，必须按 `selection_id` 冻结并持久化各分支的完整
preparation ComponentGraph 与 hash，禁止把互斥分支的 Selector 合并成一条虚构链。不允许在
运行中替换 policy、middleware 顺序或 critical subscriber。

### D16：使用分类 Registry，不建无类型通用插件框架

内建组件使用分类 Registry 和显式 bootstrap：

```python
registries.dataset_readers.register("jsonl", build_jsonl_reader)
registries.record_adapters.register("openai-messages", build_openai_messages_adapter)
registries.controllers.register("fixed-concurrency", build_fixed_concurrency_controller)
registries.protocol_clients.register("openai-chat", build_openai_chat_client)
```

每类 Registry 有自己的 factory contract、配置类型和 capability，不能把 Reader
注册到 Controller Registry。内建插件必须由 `load_builtin_plugins()` 显式导入，
可以提供分类装饰器简化实现，但不得依赖偶然 import 顺序完成注册。

只有出现真实仓库外插件需求时才启用 Python entry points discovery；entry point
也只负责向分类 Registry 注册 factory。分类 Registry 在 bootstrap/discovery 结束后
冻结；Run 组装阶段从已冻结 catalog 解析、校验并构建带 manifest 的不可变
ComponentGraph。运行期间禁止新增、覆盖或重新排序组件。

## 4. 依赖规则

```mermaid
flowchart TB
    APP[application.py] --> CONFIG[config]
    APP --> DATA[datasets]
    APP --> ENGINE[engine]
    APP --> RESULTS[results]
    ENGINE --> CORE[core]
    ENGINE --> PROTOCOLS[protocols]
    DATA --> CORE
    PROTOCOLS --> CORE
    RESULTS --> CORE
    RESULTS -. query only .-> RESULTS
```

强制规则：

```text
core        -> 只允许 Python 标准库
datasets    -> core，可使用 pandas/pyarrow/tokenizer adapter
protocols   -> core，可使用 aiohttp
engine      -> core + protocols 对外接口，不 import sqlite/pandas/tqdm
results     -> core，可使用 sqlite/pandas/rich/plotly
application -> 是唯一 composition root
```

`engine` 内的 client 端口放在 `engine/interfaces.py`，不为了“六边形纯度”再建一个全局 `ports/` 目录。端口跟随消费者，更容易找到。

## 5. 顶层主线

### 5.1 Composition root 和 `run_benchmark`

```python
@dataclass(frozen=True, slots=True)
class ComponentBinding:
    category: str
    name: str
    version: str
    config: Mapping[str, JsonValue]
    capabilities: Mapping[str, JsonValue]
    order: int

@dataclass(frozen=True, slots=True)
class ComponentGraph:
    dataset_pipeline: DatasetPipeline
    sampling: SamplingService
    sweep_planner: SweepPlanner
    engine: LoadEngine
    metrics: MetricsReducer
    repository: ResultRepository
    report_service: ReportService
    bindings: tuple[ComponentBinding, ...]

    async def aclose(self) -> None: ...

def build_component_graph(config: EffectiveConfig, registries: Registries) -> ComponentGraph:
    """唯一 composition root：从分类 Registry 解析、校验并冻结组件图。"""
    ...

async def run_benchmark(
    config: EffectiveConfig,
    components: ComponentGraph | None = None,
) -> RunResult:
    components = components or build_component_graph(config, frozen_registries())
    validate_capabilities(config, components)

    prepared = components.dataset_pipeline.prepare(config.dataset)
    run = components.repository.begin_run(config.redacted(), prepared)

    try:
        selection = components.sampling.apply(
            prepared, config.sampling, run_id=run.id
        )
        components.repository.attach_selection(run.id, selection.manifest)
        for trial_plan in components.sweep_planner.plan(config, selection):
            await run_trial(run.id, trial_plan, components)
        result = components.repository.complete_run(run.id)
        try:
            components.report_service.render_requested(result.run_id, config.output)
        except Exception as export_error:
            components.repository.record_post_process_failure(
                result.run_id, "report", export_error
            )
        return result
    except BaseException as exc:
        components.repository.fail_run(run.id, exc)
        raise
    finally:
        await components.aclose()
```

约束：

- `prepare()` 每个 Run 只做一次，Sweep 重用磁盘中的 prepared dataset。当 source/pipeline hash 完全一致时可重用已完成的只读缓存。
- 每个 Trial 的 selection cursor/ID 必须记录，避免当前 Runner 中隐式 cumulative offset。
- report 在 repository complete 后运行，报告失败不改变 benchmark result，只标记 export failure。

### 5.2 `run_trial`

```python
async def run_trial(
    run_id: str,
    plan: TrialPlan,
    components: ComponentGraph,
) -> TrialResult:
    trial = components.repository.begin_trial(run_id, plan)
    try:
        await run_warmup(trial.id, plan.warmup, components)
        await components.engine.run(trial.id, plan)
        await components.engine.drain(trial.id, plan.drain)
        summary = components.metrics.finalize(
            trial.id, plan.measurement_window
        )
        components.repository.complete_trial(trial.id, summary)
        return TrialResult(trial.id, summary)
    except BaseException as exc:
        await components.engine.abort(trial.id)
        components.repository.fail_trial(trial.id, exc)
        raise
```

预热只使用请求执行能力，但事件必须标记 `phase=WARMUP`，metrics reducer 不将它计入 steady summary。

`ComponentGraph` 是一次 Run 的完整、只读依赖图，不只是若干顶层 service 的集合。
`bindings` 必须按真实执行顺序包含 reader、adapter、transform、builder、selector、
orderer、controller/policy、protocol、middleware、observer、subscriber、sink 和
本次 Run 配置实际启用的 exporter。独立 `export` 命令使用自己的冻结 exporter binding，
不能把所有可选格式伪装成本次 Run 已执行的组件。相同 effective config、插件版本和
依赖必须得到相同 binding 顺序和 hash。

“完整”不表示在 graph 构造时提前创建所有 Trial/Request scoped 对象。Binding 必须保留
已解析、但不序列化的 typed factory 或安全的不可变实例；Dataset pipeline 和 Run scoped
client/store 可由 graph 创建并持有，Controller、Subscriber、Observer 等依赖 Trial、store、
first-turn state 或 request context 的对象在对应 scope 延迟创建。延迟创建只能调用 graph
中的冻结 factory，不得再次查询 Registry。

Plugin catalog 与 Run graph 是两个不同对象。前者保存可选 factory metadata，后者保存
本次 Run 实际使用的已解析实例、绑定顺序和资源生命周期。组件装配生命周期固定为：

```text
load builtin registrations
-> discover configured external registrations when enabled
-> resolve configured plugin names and static capabilities
-> freeze plugin catalog/registries
-> instantiate the preparation graph from the frozen catalog
-> prepare dataset -> Selection -> exact Trial allocation
-> target preflight and resolve runtime-dependent effective config/resources
-> instantiate the persisted Run graph with actual preparation bindings
-> validate final cross-component capabilities and allocation identity
-> serialize component manifest and hash
-> freeze graph
-> run
```

target preflight 可能补全 model，但固定负载的供给证明不能依赖 target 可达性。preflight 前的
graph 只用于静态 capability 校验和 preparation；持久化的 Run graph 在 allocation 后构造一次，
并组合实际 preparation bindings 与 resolved target bindings。预检失败可以留下可复用 prepared
artifact/Selection 文件，但不得创建 running Run/Trial facts。Registry freeze 负责禁止新增
factory，Run graph freeze 负责禁止 Trial 期间更换实例、顺序或配置。

## 6. 精确数据模型

### 6.1 Core input

```python
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from typing import Mapping, TypeAlias

JsonValue: TypeAlias = bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"] | None

@dataclass(frozen=True, slots=True)
class Message:
    role: str
    content: JsonValue

@dataclass(frozen=True, slots=True)
class ChatInput:
    messages: tuple[Message, ...]
    tools: tuple[Mapping[str, JsonValue], ...] = ()
    tool_choice: JsonValue = None

@dataclass(frozen=True, slots=True)
class EmbeddingInput:
    texts: tuple[str, ...]

@dataclass(frozen=True, slots=True)
class RerankInput:
    query: str
    documents: tuple[str, ...]

@dataclass(frozen=True, slots=True)
class AudioInput:
    content_ref: str
    format: str

ModelInput: TypeAlias = ChatInput | EmbeddingInput | RerankInput | AudioInput

@dataclass(frozen=True, slots=True)
class RequestTemplate:
    source_request_id: str
    input: ModelInput
    expected_input_tokens: int | None
    max_output_tokens: int | None
    historical_created_at: datetime | None = None
    historical_completed_at: datetime | None = None
    metadata: Mapping[str, JsonValue] = field(default_factory=dict)
```

`source_request_id` 来自数据集。运行时每次发送会另行生成 `request_id` 和 `attempt_id`，不将数据集 ID 当作唯一运行 ID。

### 6.2 Workload unit

```python
@dataclass(frozen=True, slots=True)
class IndependentRequest:
    unit_id: str
    request: RequestTemplate

@dataclass(frozen=True, slots=True)
class Turn:
    turn_id: str
    ordinal: int
    request: RequestTemplate
    think_time_hint: timedelta | None = None

@dataclass(frozen=True, slots=True)
class ConversationTraceRef:
    unit_id: str
    session_key: str
    user_key: str | None
    turn_count: int
    historical_started_at: datetime | None
    metadata: Mapping[str, JsonValue] = field(default_factory=dict)

WorkloadUnit: TypeAlias = IndependentRequest | ConversationTraceRef
```

`ConversationTraceRef` 只是磁盘中会话 Trace 的有界引用，不把全部 turns 带进内存。engine 通过 workload cursor 按 `(unit_id, ordinal)` 取当前 turn，SessionState 只保存 current ordinal 和必要的 context state。

不变式：

1. `turn_count > 0`。
2. store 内同一 unit 的 ordinal 从 0 开始且连续。
3. 同一 trace 的 `turn_id` 唯一。
4. store 内的 historical time 存在时不得逆序。
5. dataset transform/selector/orderer 都不得在建造后修改 trace/turn 事实。

### 6.3 Dataset manifest and selection

```python
@dataclass(frozen=True, slots=True)
class DatasetIssue:
    code: str
    severity: str
    source_ref: str
    message: str

@dataclass(frozen=True, slots=True)
class DatasetManifest:
    source_uri: str
    source_hash: str
    reader_name: str
    normalizer_name: str
    builder_name: str
    plugin_versions: Mapping[str, str]
    raw_count: int
    normalized_count: int
    unit_count: int
    rejected_count: int
    issue_counts: Mapping[str, int]
    issue_sample: tuple[DatasetIssue, ...]

@dataclass(frozen=True, slots=True)
class PreparedDataset:
    snapshot_id: str
    store_uri: str
    manifest: DatasetManifest

@dataclass(frozen=True, slots=True)
class SelectionManifest:
    selection_id: str
    selector_name: str
    orderer_name: str
    config_json: str
    seed: int | None
    selected_count: int
    selected_ids_hash: str

@dataclass(frozen=True, slots=True)
class SelectionRef:
    snapshot_id: str
    selection_id: str
    prepared_store_uri: str
    selection_store_uri: str
    manifest: SelectionManifest
```

Selection 必须把完整 unit ID 及 rank 写入 Run 专属 selection DB 的 `selection_items` 表，内存对象只保存 `SelectionRef` 和 hash。数据集内容或插件版本改变时，相同 seed 不一定产生相同结果。

`DatasetIssue` 全量写入工作库的 `dataset_issues` 表，manifest 只保存分类计数和有界 sample，避免异常数据较多时 issues 本身撑爆内存。

### 6.4 Runtime IDs and result

```python
@dataclass(frozen=True, slots=True)
class RequestSpec:
    run_id: str
    trial_id: str
    request_id: str
    attempt_id: str
    source_request_id: str
    session_id: str | None
    turn_id: str | None
    input: ModelInput
    max_output_tokens: int | None

class RequestOutcome(str, Enum):
    SUCCESS = "success"
    HTTP_ERROR = "http_error"
    PROTOCOL_ERROR = "protocol_error"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    CLIENT_ERROR = "client_error"

@dataclass(frozen=True, slots=True)
class RequestResult:
    spec: RequestSpec
    outcome: RequestOutcome
    scheduled_offset_ns: int
    started_offset_ns: int
    first_output_offset_ns: int | None
    completed_offset_ns: int
    token_offsets_ns: tuple[int, ...]
    prompt_tokens: int | None
    completion_tokens: int | None
    cached_tokens: int | None
    http_status: int | None
    error_code: str | None
    error_message: str | None
```

offset 都相对 trial monotonic origin，可持久化和离线重算。wall-clock trial started_at 单独保存。

## 7. 数据 Pipeline 契约

### 7.1 第一阶段不使用一个泛型 Pipeline 框架

直接定义业务端口：

```python
class DatasetReader(Protocol):
    name: str
    version: str
    def read(self, source: DatasetSource) -> Iterator[RawRecord]: ...

class RecordAdapter(Protocol):
    name: str
    version: str
    def normalize(self, raw: RawRecord) -> NormalizedRequest: ...

class WorkloadBuilder(Protocol):
    name: str
    version: str
    def build(self, store: SqliteWorkloadStore, snapshot_id: str) -> None: ...

class DatasetTransform(Protocol):
    name: str
    version: str
    def apply(self, record: NormalizedRequest) -> NormalizedRequest | None: ...
```

`RawRecord` 只包含一条原始记录和 source reference，Reader 不得返回整个 list/DataFrame/table。第一阶段 transform 是单条 one-to-one/filter 处理，不能缓存全量记录；需要全局状态的去重、分组和排序使用工作库和 builder 实现。

Dataset 配置和职责统一为：

```toml
[dataset]
path = "data/requests"
format = "auto"
adapter = "openai-messages"
```

- `format` 只表示物理载体，选择 `DatasetReader`。普通本地路径默认 `auto`：文件按
  suffix 严格解析为 json/jsonl/csv/xlsx/parquet/arrow，目录解析为 directory；
  无法唯一判断时在 prepare 前失败。HuggingFace、synthetic 等非普通文件源显式配置。
- `adapter` 只表示记录语义，选择 `RecordAdapter`。它不等于 HTTP protocol，不能
  根据目标 endpoint 自动改变。
- `openai-messages` 是项目统一的聊天/多模态记录格式；相同记录可以由 directory、
  JSON 或 JSONL reader 读取，再交给同一个 adapter。
- Alpaca、GSM8K、ShareGPT 等开源数据集各自注册 adapter；简单字段映射可以复用
  内部 mapper，但 `recipe` 不再作为 canonical 用户配置字段。
- Adapter 输出协议无关的 `ModelInput`：`ChatInput | CompletionInput |
  EmbeddingInput | RerankInput | AudioInput`。Dataset 与 target 只按 capability
  校验，不按 adapter/protocol 名称建立交叉表。
- Builder 根据 workload unit capability 装配：独立请求 workload 使用
  `IndependentRequestBuilder`，会话 workload 使用 `ConversationTraceBuilder`。
  如果 adapter 不能提供会话分组/排序所需字段，在 Run 前明确失败；不根据首条记录
  猜测 independent/conversation 语义。

`DatasetPipeline.prepare()` 的顺序固定：

```text
open an atomic temporary workload DB
-> stream read one raw record
-> adapt/normalize and apply transforms
-> batch insert normalized staging rows
-> build indexes for external group/order
-> workload builder writes units/turns
-> invariant validation and disk-backed profiling
-> finalize manifest and commit
-> atomically publish read-only prepared dataset
```

transform 可用于单记录脱敏、异常样本过滤和字段补齐。需要全局状态的去重使用工作库唯一键/查询；分组、会话切分和 turn 排序不实现为 transform hook，而是 `ConversationTraceBuilder` 的内部策略，保证建造不变式集中。

大文件 Reader 的实现决策：

| 格式 | 有界读取方式 |
|---|---|
| JSONL | 逐行 `json.loads` |
| JSON top-level array/object | 增加 `ijson`，使用 `items/kvitems` |
| Parquet/HuggingFace | Arrow scanner/record batches，不 `to_pylist()` |
| Excel | `openpyxl` read-only iterator，不整表 DataFrame |
| directory | 按稳定文件顺序逐文件读取，不并发收集全部 result |

对不支持真正流式的第三方格式，在压测前显式转为 JSONL/Parquet，不在 loader 内静默退回全量加载。

### 7.2 SQLite 工作库

数据工作库与结果 SQLite 分开，避免数据外排和请求结果写入争用同一个数据库。数据处理再按生命周期分为三个文件：

```text
staging-<build-id>.db (temporary):
normalized_requests(snapshot_id, row_id, source_request_id,
                  user_key, conversation_key, created_ns, completed_ns,
                  stable_sequence, request_json, metadata_json)

prepared-<snapshot-id>.db (immutable/cacheable):
dataset_snapshots(snapshot_id, status, source_hash, pipeline_hash,
                  manifest_json, created_at)
workload_units(snapshot_id, unit_id, kind, group_key,
                  historical_start_ns, input_tokens, output_tokens,
                  request_json, metadata_json)
workload_turns(snapshot_id, unit_id, ordinal, turn_id,
                  source_request_id, created_ns, completed_ns,
                  input_tokens, output_tokens,
                  request_json, metadata_json)
dataset_issues(snapshot_id, code, severity, source_ref, message)

selection-<run-id>.db (run artifact):
selections(selection_id, snapshot_id, manifest_json, created_at)
selection_items(selection_id, rank, unit_id, sample_key)
```

关键索引：

```text
normalized_requests(snapshot_id, conversation_key, created_ns,
                    stable_sequence, source_request_id)
normalized_requests(snapshot_id, user_key, created_ns,
                    stable_sequence, source_request_id)
workload_units(snapshot_id, historical_start_ns, unit_id)
selection_items(selection_id, rank)
```

SQLite 使用批量 insert；`temp_store=FILE`，cache size 受 `dataset.memory_budget_mb` 约束。Builder 从 staging 有序 cursor 流式写新的 prepared DB，成功后删除 staging DB，不在同一文件中 delete+vacuum。prepared DB 完成后以只读方式复用；selection DB 作为 Run artifact 保留完整选中 ID/rank。

工作库生命周期：

- cache key = source content hash + pipeline effective config hash + plugin version hash。
- 本地可重读文件先以有界 byte stream 计算 source hash，cache miss 再做解析/规范化；不可重读源在首次读取时同步 spool 原始 bytes 到磁盘，不在内存中 tee。
- cache 命中时只读打开，不重复规范化/分组/排序。
- cache miss 时使用 staging DB + `.prepared-building-<id>.db` 构建，完成后将 prepared 文件 rename 到内容寻址名称并删除 staging。
- 启动前检查工作目录剩余空间；构建超过 `max_work_db_bytes` 时可预期失败并清理半成品。
- `cache_policy=run-scoped` 在 Run 结束后删除 prepared DB；`reuse` 按 LRU/TTL 清理，不无限占用磁盘。selection DB 遵循 result artifact 保留策略。
- 原始 prompt/audio/image 大对象优先保存文件引用和 hash，不重复将 blob 拷贝进 SQLite。

数据画像不得把全部 token length/think time 读成 Python list。count/sum/min/max/histogram 通过 SQL 聚合或流式固定 bins 计算；精确分位数使用带索引的外排/offset query，或在 manifest 中明示标记的有界近似算法，不允许为了 profile 恢复全量内存。

### 7.3 `NormalizedRequest`

```python
@dataclass(frozen=True, slots=True)
class NormalizedRequest:
    source_request_id: str
    input: ModelInput
    user_key: str | None
    conversation_key: str | None
    created_at: datetime | None
    completed_at: datetime | None
    stable_sequence: int | None
    expected_input_tokens: int | None
    expected_output_tokens: int | None
    metadata: Mapping[str, JsonValue]
```

`ConversationTraceBuilder` 的确定规则：

1. 优先使用 `conversation_key`。
2. 没有 conversation key 时，只有配置允许才使用 `user_key`。
3. user key 作为长期账号时必须指定 idle-gap，不允许隐式把全部记录串成一个会话。
4. 组内排序键为 `(created_at, stable_sequence, source_request_id)`，缺失的键按 validation policy reject 或 quarantine。
5. idle-gap 基于相邻 request created time。若有 completed_at，think time 另行计算，不影响 session split 的默认规则。

Builder 通过上述索引获取全局已排序 cursor，每次只保留当前 row、前一 row 和当前 session 计数器。turn 随处理随写 `workload_turns`，不将一个用户或会话的全部记录收集成 list。因此即使单个 user key 对应数百万记录，builder 内存仍是有界的。

`RecordedContext` 运行时只加载当前 turn 的完整 messages。`AppendActualOutput` 需要维持 active session 的上下文，其内存与 `active_sessions * model_context_size` 相关，这是请求语义必需成本，必须受 max context/active session 校验和内存估算保护，但不得再与数据集总量相关。

## 8. 采样契约

```python
class SamplingService:
    def apply(
        self,
        prepared: PreparedDataset,
        config: SamplingConfig,
        run_id: str,
    ) -> SelectionRef: ...
```

Selector/Orderer 是 `SamplingService` 内的两步语义，第一阶段用分类函数和显式 mapping 实现，不先为每个算法建一个类。选中 ID 和最终 rank 直接写入 `selection_items`，不返回内存 tuple。

第一阶段只实现：

```text
Selector: All, FirstN, HistoricalEarliest, RandomWithoutReplacement, PerGroupQuota
Orderer: Preserve, Random, HistoricalStartTime
```

`Stratified` 等真正有需求再增加，不在第一阶段预建。

外存算法：

- `All/FirstN`：用 source rank 索引顺序 `INSERT ... SELECT ... LIMIT`。
- `HistoricalEarliest`：使用 `(historical_start_ns, unit_id)` 索引直接选最早 N 个；
  缺时间或不足 N 个时失败，不用无时间 unit 补足。
- `RandomWithoutReplacement`：对 `(seed, unit_id)` 计算稳定 64-bit hash，由 SQLite `temp_store=FILE` 做外部 `ORDER BY sample_key LIMIT N`。不使用 `ORDER BY RANDOM()`。
- `PerGroupQuota`：使用按 group key 的 window rank，排序临时数据落磁盘。
- `HistoricalStartTime`：使用 `(historical_start_ns, unit_id)` 索引生成 rank。
- `Random` orderer：使用另一个有 domain separation 的 stable hash，避免 selector/orderer 得到相同顺序键。

stable hash 算法和版本进入 selection manifest。随机选中数量再大也只增长工作库，不增长 Python 内存列表。

拒绝条件：

- session workload 不允许 Selector 返回 Turn。
- Random 必须有 seed。
- sampling 结束后必须在数据库约束上验证 unit ID/rank 不重复，除非未来明确实现 with-replacement selector。
- Sweep 不在 Runner 中自己再 slice，由 `SweepPlanner` 产生每个 Trial 的确定 selection rank range。

Sweep 不复制 selection items。`TrialInputRef` 保存 `selection_id + rank_start + rank_count`，cursor 用 rank range 读取。数据复用语义必须显式：

```text
trial_data_policy = "reuse"     # 各并发点使用同一 rank range，便于公平对比
trial_data_policy = "disjoint"  # 依次分配不重叠 range，避免 KV cache 命中
```

ACC/SLA 临时增加 Trial 时也必须由 planner 分配 range，不再用 closure 中隐式 cumulative offset。

## 9. Effective Config

### 9.1 使用可辨别联合消除无效组合

```python
class DatasetRuntimeConfig(BaseModel):
    work_dir: Path = Path("results/workload-cache")
    memory_budget_mb: PositiveInt = 512
    ingest_batch_rows: PositiveInt = 500
    ingest_batch_bytes: PositiveInt = 32 * 1024 * 1024
    prefetch_units: PositiveInt = 256
    prefetch_bytes: PositiveInt = 64 * 1024 * 1024
    cache_policy: Literal["run-scoped", "reuse"] = "reuse"
    cache_ttl_hours: PositiveInt = 168
    max_work_db_bytes: PositiveInt | None = None

class FixedConcurrencyConfig(BaseModel):
    kind: Literal["fixed-concurrency"]
    concurrency: PositiveInt
    duration_s: PositiveFloat | None = None

class RequestRateConfig(BaseModel):
    kind: Literal["request-rate"]
    request_rate: PositiveFloat
    arrival: Literal["deterministic", "poisson", "gamma"]
    burstiness: PositiveFloat = 1.0
    max_in_flight_requests: PositiveInt
    duration_s: PositiveFloat | None = None

class HistoricalReplayConfig(BaseModel):
    kind: Literal["historical-replay"]
    time_scale: PositiveFloat = 1.0
    max_in_flight_requests: PositiveInt

class FixedActiveSessionsConfig(BaseModel):
    kind: Literal["fixed-active-sessions"]
    active_sessions: PositiveInt
    max_in_flight_requests: PositiveInt
    think_time: ThinkTimeConfig
    context: ContextConfig = RecordedContextConfig()

class SessionRequestRateConfig(BaseModel):
    kind: Literal["session-request-rate"]
    request_rate: PositiveFloat
    arrival: Literal["deterministic", "poisson", "gamma"]
    max_active_sessions: PositiveInt
    max_in_flight_requests: PositiveInt
    think_time: ThinkTimeConfig
    session_admission: SessionAdmissionConfig
    ready_dispatch: Literal["fifo", "round-robin", "random"] = "round-robin"
    context: ContextConfig = RecordedContextConfig()

WorkloadConfig = Annotated[
    FixedConcurrencyConfig
    | RequestRateConfig
    | HistoricalReplayConfig
    | FixedActiveSessionsConfig
    | SessionRequestRateConfig,
    Field(discriminator="kind"),
]
```

当前实现将 `drain_timeout_s: PositiveFloat = 60` 放在所有 workload 共享的基类中，
并在 Run 前随 effective config 冻结。停止 admission 后超过该上限时，engine 必须
发布 typed drain-timeout fact、取消并等待剩余 task 收束、持久化 cancelled request
事实，并将 Trial 标记为 `drain_timeout`；不得静默截断或按 completed 处理。

`memory_budget_mb` 是数据平面和 feeder 的客户端预算，不包含模型 HTTP response body 的单请求必需峰值。校验器必须保证 ingest/prefetch/SQLite cache 各子预算之和不超过该值；rows 和 bytes 两个阈值都是先到先刷新/停止预取。

这样 fixed-concurrency 不会携带没有语义的 `request_rate=inf`，session workload 不会忘记 think-time。

### 9.2 旧配置翻译而不直接污染新模型

```python
class LegacyConfigTranslator:
    def translate(self, old: ConfigModel) -> EffectiveConfig: ...
```

翻译规则必须有 table-driven tests。旧 ConfigModel 不得进入 engine/datasets/protocols/results。

## 10. Scheduler 规范

### 10.1 Workload cursor 和有界预取

```python
class WorkloadCursor(Protocol):
    def fetch_units(
        self, max_units: int, max_bytes: int
    ) -> list[WorkloadUnit]: ...

    def fetch_turn(self, unit_id: str, ordinal: int) -> Turn: ...
    def exhausted(self) -> bool: ...
    def close(self) -> None: ...
```

cursor 使用 selection DB 的 `selection_items.rank` 驱动，并以 read-only URI attach prepared DB 获取 unit/turn，每个 Trial 使用独立只读 connection。Scheduler 不在 event loop 内直接做磁盘查询：`DatasetFeeder` 用一个专用线程/有界队列执行 `fetch_units/fetch_turn`。

预取同时受两个上限控制：

```text
dataset.prefetch_units
dataset.prefetch_bytes
```

请求大小差异很大，只有 rows 上限不足以防止大 prompt 撑爆内存。当 buffer 低于 low watermark 时才预取下一 batch，不为全部 selection 创建对象或 task。

### 10.2 Scheduler 拥有的状态

```python
@dataclass
class RuntimeState:
    phase: RunPhase
    pending_buffer: deque[WorkloadUnit]
    selection_exhausted: bool
    ready_items: ReadyQueue
    sessions: dict[str, SessionState]
    in_flight: dict[str, asyncio.Task[RequestResult]]
    timers: list[ScheduledTimer]
    permits: deque[SendPermit]
    counters: RuntimeCounters
    stop_requested: bool
```

Scheduler 是这个可变状态的唯一所有者。policy 只能读下面的 frozen snapshot：

```python
@dataclass(frozen=True)
class RuntimeSnapshot:
    now_offset_ns: int
    phase: RunPhase
    pending_count: int
    ready_count: int
    active_session_count: int
    in_flight_count: int
    available_permits: int
    counters: RuntimeCountersSnapshot
```

### 10.3 Session state

```text
PENDING  -> READY       first turn admitted
READY    -> IN_FLIGHT   current turn dispatched
IN_FLIGHT-> THINKING    request succeeds and another turn exists
IN_FLIGHT-> FINISHED    request succeeds and no turn remains
IN_FLIGHT-> FAILED      ErrorPolicy ends session
THINKING -> READY       think-time timer fires
```

不变式：

1. 一个 session 最多一个 current turn。
2. READY/IN_FLIGHT/THINKING 是互斥状态。
3. active session 指 READY/IN_FLIGHT/THINKING，不包含 PENDING/FINISHED/FAILED。
4. turn N+1 只能由 turn N terminal event + ThinkTimePolicy 产生。
5. first-output event 不触发会话离开 IN_FLIGHT。

### 10.4 Request state 与 Hook Slot

Request 生命周期必须由 scheduler/executor 共同维护为显式状态，而不是依赖散落的
before/after 回调推断：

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

状态转换和扩展权限固定如下：

| 状态/边界 | Plugin | 允许输出或副作用 |
|---|---|---|
| `READY` | `AdmissionPolicy` | `Admit`、`Defer(until, reason)`、`Reject(reason)` command |
| `ADMITTED` | `ArrivalPolicy` | 绝对 monotonic due time 或 permit |
| `SCHEDULED` | `DispatchPolicy` | 从 immutable ready snapshot 选择一个 item |
| request attempt 前 | `RequestMiddleware*` | 按冻结顺序包装 handler；每个 attempt 可观测 |
| `IN_FLIGHT/STREAMING` | `ResponseObserver*` | 发布 first-output/chunk/token 事实；不得阻塞网络读循环或修改 scheduler state |
| terminal result | `ErrorPolicy` | retry、end-session、skip-turn、abort 等受控 command |
| command apply 后 | `EventSubscriber*` | 指标、持久化、进度和 tracing；不能改变已发生事实 |
| runtime snapshot 更新后 | `StopPolicy` | continue、stop-admission、drain、abort command |

`REJECTED` 是请求终态事实；`DEFERRED` 必须包含可复现的 due time 和原因。Policy
不得持有 `RuntimeState`、ready queue 或 session dict 的可变引用。多个 middleware、
observer 和 subscriber 的顺序、版本、配置、criticality 进入 component manifest。

状态事实与指标口径分开定义：状态机可以先准确记录 rejected/deferred/retry attempt，
但它们是否计入 request total、failed、permit unmet、排队延时和 `request_results`，必须由
独立的指标/持久化契约明确后才能接入生产结果，不能由某个 Hook 隐式决定。

### 10.5 第一阶段的 policy 边界

不定义一个包含六个随意 policy 的公开 `WorkloadPlan`。首先实现五个受控的 workload controller：

```python
class WorkloadController(Protocol):
    def initialize(self, state: RuntimeState) -> list[Command]: ...
    def on_clock(self, snapshot: RuntimeSnapshot) -> list[Command]: ...
    def on_request_terminal(
        self, snapshot: RuntimeSnapshot, result: RequestResult
    ) -> list[Command]: ...
```

```text
FixedConcurrencyController
RequestRateController
HistoricalReplayController
FixedActiveSessionsController
SessionRequestRateController
```

controller 内部可组合 ThinkTimePolicy/ContextPolicy/ArrivalGenerator/ReadySelector，但顶层 config 只允许上述受测组合。这比向用户暴露任意 policy graph 更容易验证。

### 10.6 Command

```text
AdmitRequest(unit_id)
AdmitSession(unit_id, session_id)
MakeTurnReady(session_id, turn_id)
CreatePermit(permit_id, expires_at)
DispatchRequest(ready_id, permit_id?)
ScheduleThinkTimer(session_id, due_at)
FinishSession(session_id)
FailSession(session_id, reason)
RecordUnmetPermit(permit_id)
StopAdmission(reason)
BeginDrain
AbortTrial(reason)
```

`apply(command)` 先校验不变式，再原子修改 state，最后发布 event。controller 不得直接 append/pop 队列。

### 10.7 主循环

```python
async def run(self, trial_id: str, selection: SelectionRef) -> None:
    self.cursor = self.feeder.open(selection)
    await self._refill_bounded_buffer()
    self._apply_all(self.controller.initialize(self.state))

    while not self._is_finished():
        if self._needs_refill():
            await self._refill_bounded_buffer()
        now = self.clock.monotonic_ns()
        self._fire_due_timers(now)
        self._expire_due_permits(now)
        self._collect_completed_tasks()

        commands = self.controller.on_clock(self._snapshot(now))
        self._apply_all(commands)
        self._dispatch_valid_commands()

        timeout = self._time_until_next_timer_or_permit(now)
        await self._wait_for_completion_timer_or_stop(timeout)
```

禁止为每个未发请求预先创建一个 asyncio task，以免大数据集产生过量 task 和内存。

### 10.8 各 workload 的确定语义

#### Fixed concurrency

- 初始 dispatch `min(N, unit_count)` 个请求。
- 每个 terminal result 释放一个 slot 并补一个。
- duration 到达时停止新 dispatch，然后 drain。

#### Request rate

- ArrivalGenerator 按 trial monotonic origin 产生绝对 due time，不逐次 sleep 累积漂移。
- permit 到期且有 ready request，dispatch 一个。
- 无 ready request 则记 unmet 并使 permit 失效，不补发。
- `max_in_flight_requests` 满时同样记 unmet/backpressure，不无限堆积 task。

#### Historical replay

- due offset = `(record.created_at - first.created_at) / time_scale`。
- 同 due time 使用 selection manifest 顺序作稳定 tie-breaker。
- 超过 in-flight 保护时记 late dispatch，不丢失；报告 target due 与 actual dispatch lag。

#### Fixed active sessions

- 初始 admit N 个 trace，这些会话立即计为 active。
- first turn READY 后可立即 dispatch，受 in-flight protection 限制。
- session THINKING 时仍占 active slot。
- FINISHED/FAILED 释放 slot，立即 admit 下一个 trace。
- 数据耗尽后不循环；长稳压需要未来显式 with-replacement selection。

#### Session request rate

- 同时维护 pending traces 和 active READY turns。
- 全局只有一个 request permit generator。
- 新 session 首轮也必须消耗 request permit。
- session admission policy 决定新首轮和 active READY turn 的竞争。
- 无可发 turn 时 permit 记 unmet 并失效。
- 报告 target/actual RPS、session arrival rate、active sessions、ready queue、unmet permit 和 dispatch lag。

## 11. Protocol 和 RequestExecutor

### 11.1 端口

```python
class InferenceClient(Protocol):
    async def execute(
        self,
        spec: RequestSpec,
        observer: ResponseObserver,
    ) -> RequestResult: ...

class ResponseObserver(Protocol):
    def on_first_output(self, offset_ns: int) -> None: ...
    def on_token(self, offset_ns: int) -> None: ...
```

`InferenceClient` 返回一个 terminal `RequestResult`。first-output/token 通过 observer 立即发布进度事件，但 observer 不能阻塞网络 read loop 做磁盘 I/O。

### 11.2 OpenAI chat 内部拆分

```text
OpenAIChatEncoder: RequestSpec -> HttpRequest
AioHttpTransport: HttpRequest -> AsyncIterator[HttpChunk]
OpenAIChatDecoder: HttpChunk -> ResponseDelta/Usage/Completed/Error
OpenAIChatClient: orchestrates the three and builds RequestResult
```

decoder 是纯状态机，使用保存的 stream fixture 离线测试。计时由 client/clock 完成，decoder 不调用 `time.*`。

### 11.3 Middleware

```python
class RequestHandler(Protocol):
    async def __call__(self, spec: RequestSpec) -> RequestResult: ...

class RequestMiddleware(Protocol):
    name: str
    version: str
    def wrap(self, next_handler: RequestHandler) -> RequestHandler: ...
```

第一阶段只实现 timeout 和 request header middleware。重试暂不实现，因为它涉及 logical request/attempt 指标语义，必须先有契约测试。

## 12. EventHub 精确语义

### 12.1 Event envelope

```python
@dataclass(frozen=True, slots=True)
class EventEnvelope:
    event_id: str
    sequence: int
    schema_version: int
    run_id: str
    trial_id: str
    phase: RunPhase
    wall_time: datetime
    monotonic_offset_ns: int
    payload: EventPayload
```

第一阶段 payload：

```text
TrialStarted, PhaseChanged, TrialDraining, TrialCompleted, TrialFailed
SessionStarted, SessionReady, SessionThinking, SessionCompleted, SessionFailed
RequestScheduled, RequestStarted, FirstOutputReceived
RequestCompleted, RequestFailed, RequestCancelled
PermitCreated, PermitUnmet, QueueSampled, ClientLagSampled
```

### 12.2 交付决策

`EventHub.publish()` 按以下顺序执行：

1. 同步更新 in-memory metrics reducer。
2. terminal/session/trial event 放入有界 persistence queue，队列满时 backpressure，不丢失。
3. progress/tracing subscriber 收到可合并或 best-effort 副本。

SQLite writer 默认每 200 条或 200ms 批量提交，两者先到者触发。这是可配置的客户端性能参数，必须进入 run manifest。

token event 默认不逐个写 SQLite，由 `RequestResult.token_offsets_ns` 批量保存。调试模式可显式开启逐 token event sink。

### 12.3 错误行为

- metrics reducer 失败：立即 abort trial，因为结果已不可信。
- SQLite writer 失败：停止 admission，drain in-flight，trial 标记 `INCOMPLETE_PERSISTENCE`。
- progress/tracing 失败：记录 subscriber error，不停 trial。
- MySQL/export 失败：run 结果仍有效，记录 post-process failure。

## 13. Metrics 与存储

### 13.1 事实和派生值分开

```text
事实:
  scheduled/start/first-output/completed offsets
  token offsets/counts
  outcome/error/status
  session lifecycle offsets
  permit/queue/client-lag samples

派生:
  TTFT/E2E/ITL/TPOT
  RPS/TPS/goodput
  percentiles
  session duration/success rate
  SLO pass/fail
```

派生值的公式只放在 `benchmark/results/formulas.py`。console、Excel、HTML、MySQL 都不重复实现公式。

### 13.2 第一阶段 SQLite schema

```text
schema_info(version, applied_at)
runs(run_id, status, effective_config_json, run_manifest_json,
     dataset_hash, tool_version, started_at, completed_at, error)
trials(trial_id, run_id, status, workload_kind, workload_config_json,
       selection_manifest_json, monotonic_origin_wall_time,
       started_at, completed_at, error)
logical_requests(request_id, trial_id, source_request_id, session_id, turn_id,
       outcome, terminal_attempt_id, offered_ns, completed_ns,
       attempt_count, retry_count)
request_results(attempt_id, request_id, trial_id, source_request_id,
       session_id, turn_id, outcome, scheduled_ns, started_ns,
       first_output_ns, completed_ns, token_offsets_json,
       prompt_tokens, completion_tokens, cached_tokens,
       http_status, error_code, error_message)
session_results(session_id, trial_id, source_unit_id, outcome,
       started_ns, completed_ns, turns_started, turns_completed, error_code)
metric_points(trial_id, scope, scope_id, window, metric,
       statistic, value, unit, formula_version)
post_process_executions(execution_id, run_id, kind, plugin_name, plugin_version,
       config_json, status, artifact_path, artifact_hash,
       started_at, completed_at, error)
```

`summary_data` 在过渡期作为 compatibility projection，由 repository/report query 生成，不是新 schema 的事实表。

### 13.3 Run manifest

必须包含：

- 脱密 effective config 及 hash。
- dataset source hash、pipeline stage/plugin 名称、版本、配置、capability 和执行顺序。
- selected unit ID hash 和顺序。
- selector/orderer/controller/policy/protocol/middleware/observer/subscriber/sink
  的名称、版本、配置、capability、criticality 和顺序。Exporter 不因“catalog 中可用”
  就写入 Run manifest；每次实际 export/sync 单独追加 post-process execution。
- 完整冻结 `ComponentGraph` 的 manifest 与 hash；报告必须能展示实际绑定，不得只显示
  用户输入的别名。多个 Selection 分支必须另按 `selection_id` 保存完整 preparation
  ComponentGraph 与 hash，并由 Trial 的 `selection_id` 引用。
- prepared snapshot、Selection、Trial allocation 及其 ID/hash；若 runtime resource 在 allocation
  后解析，effective config 记录 resolved identity，而 dataset manifest/ComponentGraph 仍记录
  preparation 时实际使用的 binding，二者不得混写。
- Python/工具版本、target model、软硬件快照。
- SQLite batch/queue 参数。
- warmup/steady/drain 窗口。

Run composition root 必须先完成 dataset `prepare()`、Selection 和完整固定 Trial allocation，
再执行 target preflight。预检通过 `/v1/models` 确认服务可达；省略 `target.model` 时解析并
冻结 resolved model。若 token eligibility 的 prepared facts 不完整且 auto tokenizer 又依赖未知
model，必须在 preflight 前本地失败；facts 完整时 tokenizer identity 可在 allocation 后解析。
预检失败不得创建 running Run/Trial 记录，也不得删除可复用 prepared artifact 或无关数据。

API key、Authorization、原始 prompt/response 默认不进 manifest。

### 13.4 结果分析也必须有界

数据集流式化后，不能在报告阶段再把数百万 request rows 整表读入 pandas：

- online reducer 保存有界统计状态；需要精确 percentile 时将数值写 metric sample table/外排，或明确使用有版本的近似算法。
- report query 默认只读 trial/session 聚合和有界分布 bins。
- CSV 明细导出用 `fetchmany()` 逐批写。
- Excel 明细超过行数上限时拒绝或分卷，不先构建全量 DataFrame。
- HTML 不嵌入全部 request rows，只嵌入聚合/降采样数据。
- offline recompute 使用 request result cursor，不 `SELECT * -> DataFrame`。

## 14. 旧功能映射和兼容决策

| 旧模式 | 当前实际语义 | 新路径 | 迁移决策 |
|---|---|---|---|
| dynamic, `request_rate=inf`, finite concurrency | 一次创建 task，semaphore 限 in-flight | FixedConcurrency | 第一批迁移 |
| dynamic, finite request rate | 全局 gamma/poisson arrival + semaphore | RequestRate | FixedConcurrency 后迁移 |
| dynamic `use_time_replay` | 按 interval/时间排序发送 | HistoricalReplay + selector/orderer | `time-replay` dataset adapter 退役；chat/completion 使用 canonical adapter |
| dynamic `per_user_replay` | user 内串行，无 think time，request_rate 不控制 | 会话引擎 + zero think time | 保留旧路径直到 session engine 完成 |
| multi-turn | 多进程、每 client 闭环 pacing、actual output context | 会话引擎 + AppendActualOutput | 最后迁移，不假装无损翻译 |
| static sweep | 合成/筛选数据 + concurrency sweep | Sampling + SweepPlanner + FixedConcurrency | dynamic 稳定后迁移 |
| cycle | 固定 worker 循环、少统计 | future with-replacement + FixedConcurrency | 不在第一阶段 |

旧 CLI/TOML 不直接删除。在兼容期间：

```text
old CLI/config -> LegacyConfigTranslator -> EffectiveConfig -> new application
```

无法精确翻译的路径继续调用 legacy engine，打印明确 deprecation/semantics warning，不用一个看似相似的新策略替代。

## 15. 逐 PR 实施顺序

### PR 0：创建可对照的 fixture 基线

修改范围：只加 tests/fixtures 和 characterization tests。

必须固定：

- OpenAI stream text/reasoning/tool-call/usage/error chunk。
- 10-100 个请求的 fake server。
- 现有 TTFT/E2E/token/throughput 结果。
- SQLite request row/summary required columns。
- 旧引擎的发送数、terminal result 数和客户端开销基线。

退出门禁：全部 fixture 离线可运行，已知 bug 以 xfail/reason 明示。

### PR 1：`core` 和 `datasets` 纯数据链路

新增：

```text
benchmark/core/models.py
benchmark/core/events.py
benchmark/datasets/interfaces.py
benchmark/datasets/pipeline.py
benchmark/datasets/readers.py
benchmark/datasets/store.py
benchmark/datasets/cursor.py
benchmark/datasets/openai_messages.py
benchmark/datasets/builders.py
benchmark/datasets/sampling.py
```

先只把 `openai-messages` fixture 流式转为 prepared dataset + selection DB，不切主路径。

退出门禁：

- independent/trace prepared dataset golden 一致。
- group/order/idle-gap 有表驱动测试。
- selector/orderer 在相同 seed 和 prepared dataset 上产生相同 selection hash/rank。
- JSONL/JSON/Parquet/Excel 的大文件路径不使用 `json.load`、`to_pylist()` 或整表 DataFrame。
- 使用 200 万条生成记录的 nightly 测试验证 RSS 不随记录数线性上升。
- 构建中断不会产生可用 cache，重试可清理半成品。
- `core` 只 import 标准库。

### PR 2：OpenAI chat protocol

新增：

```text
benchmark/protocols/interfaces.py
benchmark/protocols/openai_chat/encoder.py
benchmark/protocols/openai_chat/decoder.py
benchmark/protocols/openai_chat/client.py
benchmark/protocols/http_transport.py
```

退出门禁：

- encoder/decoder 无网络单测。
- fake server 覆盖 stream/non-stream/4xx/5xx/timeout/cancel。
- Authorization 不出现在 event/log/manifest。
- protocol 不 import stats/saver/runner。

### PR 3：FixedConcurrency engine + in-memory metrics

新增：

```text
benchmark/engine/interfaces.py
benchmark/engine/state.py
benchmark/engine/commands.py
benchmark/engine/controllers/fixed_concurrency.py
benchmark/engine/scheduler.py
benchmark/engine/request_executor.py
benchmark/results/metrics.py
benchmark/results/formulas.py
```

退出门禁：

- fake clock 下并发不变式通过。
- 不为全数据集预创建 tasks。
- scheduler pending buffer 同时满足 prefetch units/bytes 上限，数据库查询不阻塞 event loop。
- 每 request 仅一个 terminal outcome。
- 取消/超时释放 slot。
- golden metrics 在公式容差内一致。

### PR 4：SQLite + application + legacy dynamic cutover

新增：

```text
benchmark/results/repository.py
benchmark/results/sqlite.py
benchmark/results/migrations/001_initial.sql
benchmark/results/report_service.py
benchmark/application.py
benchmark/config/effective.py
benchmark/config/legacy.py
```

修改 `DynamicRunner` 使 fixed-concurrency 路径调用新 application，保留 feature flag 供 CI 双跑，不长期暴露给用户。

退出门禁：

- 旧 dynamic CLI/TOML 例子无需改动。
- new/old 对同 fixture 的请求数、outcome 和指标对齐。
- SQLite 中可追溯 run -> trial -> request。
- 禁用 export/MySQL/progress 不改变执行结果。
- 新路径的 p95 dispatch overhead 不高于基线预先约定阈值。

### PR 5：RequestRate + HistoricalReplay

退出门禁：

- fake clock 下 due time 和 seed 确定。
- permit 未满足不补发。
- report target/actual rate、unmet permits、dispatch lag。
- 实际不预创建全部 task。

### PR 6：Session lifecycle + FixedActiveSessions

退出门禁：

- 会话内最多一个 in-flight turn。
- next turn 不早于 previous terminal + think time。
- THINKING 占 active slot。
- session 完成后补位。
- request/session/trial 三层指标齐全。

### PR 7：SessionRequestRate + 真实回放

退出门禁：

- 全局唯一 permit generator。
- 新 session 首轮消耗 permit。
- READY 空时不跳过会话约束。
- admission policy 与 session arrival rate 可观测。
- 新方案文档中要求的 request/session/system 指标全部有存储和报告证据。

### PR 8：迁移旧 multi-turn 与退役大类

只在 PR 6/7 稳定后执行。将旧 actual-output behavior 映射为 `AppendActualOutput`，对旧 per-client pacing 提供明确 legacy 兼容模式或发布语义变更说明，不做静默变更。

## 16. 验收矩阵

| 维度 | 必须证明什么 | 证据 |
|---|---|---|
| 行为兼容 | 已迁移旧模式未被静默改语义 | old/new fixture comparison |
| 数据可复现 | 相同 prepared dataset/config 选中相同 ID 和顺序 | manifest golden test |
| 数据内存有界 | 数据量增长不导致 RSS 线性增长 | 10万/100万/200万条 RSS 阶梯测试 |
| 外存选择正确 | 随机/分组/时间顺序选择不依赖全量内存列表 | selection DB golden + query plan |
| 磁盘生命周期 | 半成品、cache 重用和 LRU/TTL 清理正确 | fault injection + cache lifecycle test |
| 调度可证明 | 并发、到达和 session 不变式成立 | fake-clock model tests |
| 协议正确 | stream/non-stream/error/usage 解析正确 | offline decoder fixtures |
| 指标正确 | 在线和离线公式一致 | golden RequestResult set |
| 持久化完整 | 所有 terminal request/session 可追溯 | repository contract test |
| 客户端不成瓶颈 | event loop/sink 没有污染 target load | lag, queue high-water, CPU, dispatch overhead |
| 故障语义 | metrics/persistence/progress/MySQL 失败各按契约处理 | fault-injection tests |
| 依赖边界 | core/engine 未再混入 I/O/report | import boundary check |

每个 PR 需同时提供：

```text
unit/contract test output
old/new behavior comparison when applicable
SQLite migration verification when applicable
client overhead result when hot path changes
updated effective config/schema example
```

## 17. 明确不在第一阶段做的事

- 不拆微服务。
- 不实现分布式 scheduler。
- 不为只有一个实现且不是生命周期边界的普通 helper 建 factory/registry；Reader、
  Adapter、Builder、Selector、Orderer、Controller、Protocol、Subscriber、Sink、
  Exporter 等既有多实现的扩展类别必须使用各自的分类 Registry。
- 不开放用户任意组合 policy graph。
- 不迁移全部数据集和协议后才切第一条主路径。
- 不用通用 HookManager 取代类型端口或分类 Registry。
- 不实现逐 token 默认入库。
- 不在新指标契约前实现自动重试。
- 不在新 session engine 完成前删除旧 multi-turn。

## 18. 第一个开发任务

不先创建全部目录空壳。第一个开发任务是 PR 0：

1. 从当前 OpenAI chat 请求保存脱敏 stream/non-stream fixture。
2. 建 fake aiohttp server，可控制 chunk 时间、HTTP 错误、超时和取消。
3. 将当前 `MetricsAccumulator` 对这批 fixture 的结果固定为行为基线。
4. 将已知的错误与需保留的兼容行为分开标记。
5. 测量当前链路在小/中等请求量下的 CPU、event-loop lag 和 dispatch overhead，作为后续热路径门禁。

PR 0 没有完成前，不开始搬运 Runner 或创建大量新抽象。

## 19. 代码量压缩目标

### 19.1 当前基线

2026-07-17 的仓库快照：

| 范围 | 历史 Python 物理行数 |
|---|---:|
| `benchmark/` 总计 | 18,418 |
| 非空且非纯 `#` 注释 | 约 14,771 |
| `benchmark/data_loader` | 5,050 |
| `benchmark/runner` | 4,155 |
| `benchmark/utils` | 4,044 |
| `benchmark/stats` | 2,364 |
| `benchmark/config` | 1,492 |
| `benchmark/request_func` | 1,313 |

超大文件：

| 文件 | 行数 | 主要问题 |
|---|---:|---|
| `utils/export/gen_report_universal.py` | 2,263 | CLI、数据源、对比计算、HTML/Excel/CSV 混合 |
| `runner/executor/multi_turn_benchmark.py` | 1,061 | 调度、请求、多进程、统计混合 |
| `config/args_parser.py` | 933 | 参数声明、翻译、子命令执行混合 |
| `stats/metrics.py` | 850 | 模型、公式、打印、序列化混合 |
| `runner/dynamic.py` | 662 | 数据、Sweep、执行、保存、导出混合 |
| `runner/executor/constant.py` | 581 | 大段预热样本被写进 Python 源码 |

这些数字不等于所有代码都无用，但已经足以证明“只拆文件、不删重复”不是合格重构。

### 19.2 数量门禁

完成 PR 0-8 并退役对应旧路径后：

```text
perf_benchmark/ 手写 Python AST 规范化逻辑行 <= 9,250
单个手写 Python 文件 <= 460 AST 规范化逻辑行
单个函数 <= 80 行，超过需在 review 说明原因
新核心主线代码（core + engine + application）<= 2,600 AST 规范化逻辑行
```

代码量通过 `ast.parse()` + `ast.unparse()` 后的规范化逻辑源码统计，空行、手工压长行和 formatter 换行都不改变结果。所有 Python 必须通过 Ruff format/check；不允许为了达标删除规范空行、关闭 formatter、把多个语句塞到同一行，或把 Python 逻辑改写成巨大 JSON/YAML/模板。生成文件、SQL migration、HTML/CSS/JS 静态模板和脱敏测试 fixture 不计入。

过渡期 old/new 双路径并存时，`benchmark/` 不得超过 20,500 行。每个新路径 PR 必须标记对应的旧代码删除 PR，不允许 compatibility facade 无期保留。

逻辑行只是结果指标，必须通过删除重复主线、共享 query model、显式 mapping 和职责拆分达标，不能合并不相关职责。同时仍必须满足依赖边界、lint、测试覆盖和性能门禁。

### 19.3 减少代码的具体来源

#### A. 合并 Runner/Executor，不再按模式复制主线

当前 `Runner`、`DynamicRunner`、`MultiTurnRunner`、`ModelBenchmark`、`MultiTurnBenchmark` 及 controller/base 大约 2,900 行。

目标：

```text
application + scheduler + controllers + request executor <= 1,900 行
```

压缩方式：

- 只有一个 Run/Trial 主线。
- 共用一个 scheduler state/command loop。
- workload controller 只实现差异决策，不复制 HTTP、统计、进度和保存。
- 退役旧多进程主线后直接删除，不保留继承树。

#### B. 一个 HTTP transport，协议文件只保留 payload/decoder 差异

当前 9 个主要 request function 重复 session POST、header、error、timeout 和 result 组装，`request_func` 共 1,313 行。

长期目标：

```text
protocols/ <= 700 AST 规范化逻辑行（包含分类 Registry 和 binding manifest）
```

Ticket 03 将 bounded server-diagnostics transport/parser 放回 protocols 后，临时可执行门禁
精确固定为 867；issue 10 必须恢复上述长期目标，不得以迁回 application 绕过职责边界。

每个新 protocol 通常只新增 encoder/decoder 和 fixture，不新建一份完整 aiohttp 流程。

#### C. 数据集使用共享 reader + record adapter

`data_loader` 当前 5,050 行。`jsonkv/sznsh/sale_agent/mediway/code_review` 等类都重复了构造、tokenize、shuffle、slice 和 fixed-output-len 逻辑；GSM8K/HumanEval/MBPP 重复 HuggingFace/Parquet 读取；synthetic 存在两份大量重叠实现。

目标：

```text
datasets/ <= 2,500 AST 规范化逻辑行（包含 Reader/Adapter/Builder/Selector/Orderer Registry）
```

压缩方式：

- JSON/JSONL/Excel/Parquet/directory 物理读取只各有一份。
- 简单数据集用共享 mapper 实现 `RecordAdapter`，不再每个写 70-100 行类；mapper
  是 adapter 的内部复用方式，不形成公开 `recipe` 配置层。
- tokenize、filter invalid length、fixed output override 各只实现一次。
- sample/shuffle/slice 全部移到 Selector/Orderer，loader 不再有 `sample_requests()` 复制。
- 合并两份 synthetic 核心，单轮/多轮只用 builder 组装不同 workload unit。

字段 mapper 不应演变成一门 DSL；复杂数据集仍可以使用专用 adapter。

#### D. 配置以 TOML + `--set` 为新主入口

`config` 当前 1,492 行，其中 `args_parser.py` 933 行，CLI 与 ConfigModel 手工重复字段。

长期目标：

```text
config/ + new CLI <= 800 行
```

新 CLI 主路径仅保留子命令、`--config`、`--set path=value`、少量通用选项。旧几十个扁平 flag 在兼容期由 legacy parser 处理，迁移完成后删除，不在新 CLI 复制一遍。

#### E. 统计、保存和报告共用一个 query model

当前 `stats` 2,364 行，`utils` 4,044 行，包含多份指标序列化、SQL 列、Excel 格式化、MySQL 转换和报告数据清洗。

目标：

```text
results/ + 少量通用 utils <= 4,000 行
```

压缩方式：

- metrics formula 只有一份。
- SQLite schema 和 metric catalog 产生 query/export column，不多处手工重复列表。
- `ReportModelBuilder` 只做一次数据对齐/对比/SLO 观点构建。
- HTML/Excel/CSV 只做 renderer，不各自 load/normalize/calculate。
- HTML/CSS/JS 静态资源放模板文件，不内嵌在 Python 巨大字符串中。
- MySQL 使用 repository projection/outbox，不重新提取一遍 ConfigModel。

#### F. 大型常量不放 Python 源码

`runner/executor/constant.py` 中约 581 行主要是预热 prompt 数据。应迁到 `repository/datasets/warmup/*.json`，由数据读取器加载和 hash，Python 只保留少量默认引用。这是数据与代码分离，不是为了行数指标搬运逻辑。

### 19.4 防止“抽象通胀”

新增抽象需满足至少一项：

1. 已经有两个不同实现。
2. 第二个实现就在当前 PR 或下一个已排期 PR。
3. 用于隔离外部 I/O，使核心可使用 fake 测试。
4. 它是必须强制的业务不变式边界。

禁止：

- 只有一行转发的 Manager/Service/Factory 套层。
- 每个数据集一个继承类。
- 每个 event 一个独立文件。
- 为每个类都建 ABC + Factory + Registry。
- 在没有实际插件需求时引入通用 plugin framework。

无状态的单一变换优先使用函数；数据优先 dataclass/Pydantic model；只在需要生命周期、状态或多实现端口时使用类。

### 19.5 每个 PR 的代码净值审计

PR 描述必须增加：

```text
Production Python LOC before / after
Added files / deleted files
New abstractions and their second implementation or test boundary
Legacy code scheduled for deletion
Duplicated paths temporarily retained and expiration PR
```

从 PR 4 开始，每个完成某功能切换的 PR 原则上必须 `deleted production LOC >= added production LOC`。
若因双跑验证或新增可独立验收的能力无法立即删除，后续删除 ticket/PR 必须已创建，写明恢复前一
可执行基线的量化门禁和不得删除的行为测试，否则不合并。

## 20. 内存与磁盘验收门禁

### 20.1 内存复杂度

数据处理和调度额外内存的目标上界：

```text
O(ingest_batch_bytes
  + sqlite_cache_bytes
  + prefetch_bytes
  + active_sessions * active_context_bytes
  + in_flight_requests * response_buffer_bytes)
```

公式中不得出现 dataset total rows/bytes。对 `RecordedContext` 场景，active context 只是当前 turn input；对 `AppendActualOutput` 场景，必须在运行前估算 active sessions 与 max context 的上界。

### 20.2 自动化测试

| 测试 | 要求 |
|---|---|
| eager-read guard | Reader/normalizer 不得在下游消费前拉取无界记录 |
| 10万/100万/200万条阶梯 | 扣除 tokenizer/基础进程后，peak RSS 不随 rows 线性增长 |
| 单用户 200 万条 | group/sort/sessionize 不收集完整 group |
| random N/all order | 选择/rank 落磁盘，Python 不生成全量 ID list |
| 大 prompt | rows/bytes 双阈值中 bytes 阈值先生效 |
| slow scheduler | feeder 队列达上限后停止读取 |
| slow disk/disk full | pipeline 可预期失败，清理 staging，不留可用假 cache |
| cache reuse | 不再运行 normalizer/builder，prepared DB 以只读方式打开 |

CI 使用较小阶梯验证管线结构，nightly 使用至少 200 万条和一个超过可用内存的生成 JSONL 验证 RSS。不要在测试中先生成内存 list 再写数据，fixture generator 本身也必须流式。

### 20.3 可观测性

数据准备和运行期至少记录：

```text
raw/normalized/unit/rejected counts
ingest rows/s and bytes/s
staging/prepared/selection DB bytes
external sort duration
process RSS high-water mark
prefetch units/bytes high-water mark
feeder wait time and scheduler wait time
cache hit/miss and cache key
```

这些是压测客户端自身的健康指标，不混入模型服务性能指标，但必须进入 Run manifest/诊断报告。
