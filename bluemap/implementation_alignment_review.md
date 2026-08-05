# 蓝图与当前实现对齐审计

## 1. 结论

蓝图的核心方向不需要推翻：主流程应当固定，变化点应当以分类、强类型
Hook Slot 暴露，Plugin 是运行前绑定到 Slot 的实现。不应建立一个传递
`dict` 的通用 HookManager，也不应让插件直接修改 scheduler 的 queue/session map。

当前实现已经向蓝图的本轮范围收口。数据集、选择/
排序、workload、protocol、middleware、observer、subscriber、sink 和 exporter
已有分类 Registry，application 也已经统一负责 bootstrap/freeze。唯一入口会显式
装载 dataset builtin、校验所有内建分类 catalog 非空，再统一冻结。各分类 factory
仍由所属模块定义和装饰器注册，composition root 只显式导入并验证完整性。
`ComponentGraph` 已保留不进入 manifest 的已解析 factory，但还没有统一拥有
Run scoped 实例和 close lifecycle。Controller 具体类型路由和两份会话主循环
已删除；独立请求 controller 和会话 admission policy 都已读取 immutable snapshot
并返回 typed command，由 scheduler 路径校验和 apply。独立 Logical Request 的
`READY/ADMISSION_PENDING/DEFERRED/REJECTED/EXPIRED/ADMITTED` 转换已经由真实
`AdmitRequest/DeferRequest/RejectRequest` command 驱动；只有 Admit 后才创建 Attempt。
仍可继续深化但不阻塞本轮蓝图的部分是：session terminal/readiness/timer 状态尚未全部
command 化，Run scoped client/store 的 close lifecycle 仍由 application 事务边界管理。

### 1.1 蓝图修改结论

核心架构不需要重画。D8/D16 的术语和范围已经统一为“分类、强类型 Hook Slot”与
“分类 Registry”，同时明确不建设传递可变 `dict` 的通用 HookManager。数据阶段的
校验/profile 仍是固定 pipeline 步骤，未被虚构成当前不存在的 Plugin。固定步骤继续由
主流程直接实现；只有真实变化点才形成 Slot。Policy 只能返回 command，subscriber
只能观察事实，二者不能绕过 scheduler 修改状态。

## 2. 固定主流程

```text
load config
-> bootstrap/discover plugin registrations
-> freeze plugin catalog
-> resolve configured names and validate static capabilities
-> build preparation graph
-> prepare dataset snapshot -> create selection -> exact Trial allocation
-> target preflight and resolve runtime-dependent config/resources
-> build + validate + freeze truthful Run ComponentGraph
-> schedule and execute requests
-> persist immutable facts
-> reduce metrics
-> run sinks/exporters
```

主流程只拥有阶段顺序、状态转换、错误边界和资源生命周期。具体格式、
数据语义、采样算法、负载策略、HTTP 协议和输出样式由对应 Slot 的 Plugin 提供。

这里需要区分两个冻结对象：

- Plugin catalog/Registry 保存“有哪些 factory 可以选”，进程启动阶段统一注册后冻结；
- `ComponentGraph` 保存“这次 Run 实际选中了哪些实例、顺序和资源”，最终配置解析后构建并冻结。

当前实现已完成前者。Run 入口先冻结 catalog，以 preparation graph 完成
dataset/selection/allocation，再执行 target preflight，并用实际 preparation bindings 与
resolved target 构造持久化 Run graph；
graph binding 同时保留不进入 manifest 的已解析 factory/中间件实例。Dataset prepare、
Selector/Orderer、Protocol、Middleware、ResponseObserver、Subscriber、Controller 及其
会话 policy 已可从 graph 创建。单绑定 Slot 由 `ComponentGraph.plugin()` 校验恰好一个，
多绑定 Slot 由 `plugins()` 返回冻结顺序；sweep trial 的 workload manifest 也直接从 graph
绑定派生，不再重新查询 Registry。尚未完成的是：让 graph 统一管理 Run scoped
client/store 等资源的 close lifecycle，以及让 Reporter/Exporter 的实际执行绑定完整进图。

## 3. Hook Slot 与 Plugin 的准确含义

Hook 不等于“任意回调”。本项目中 Hook 是主流程预留的强类型 Slot：

| 阶段 | Slot | 绑定数 | 允许的行为 |
|---|---|---:|---|
| 读取 | `DatasetReader` | 1 | 有界地输出 `RawRecord` |
| 语义适配 | `RecordAdapter` | 1 | 输出 `NormalizedRequest` |
| 单记录变换 | `DatasetTransform` | 0..N | 脱敏、过滤、补字段；不持有全量数据 |
| unit 构建 | `WorkloadBuilder` | 1，由 workload 类型选择 | 构建独立请求或会话 |
| 选择 | `Selector` | 1 | 决定选哪些 unit |
| 排序 | `Orderer` | 1 | 决定已选 unit 的供给顺序 |
| 负载 | `WorkloadController`/Policy | 1 + 受控组合 | 读 snapshot，返回 command |
| 协议 | `ProtocolClient` | 1 | wire encode/decode，不决定何时发送 |
| 请求前 | `RequestMiddleware` | 0..N | 按冻结顺序包装一次 attempt |
| 请求中 | `ResponseObserver` | 0..N | 观测 first-output/chunk/token，不改 scheduler |
| 事实观测 | `EventSubscriber` | 0..N | 指标、存储、进度、tracing |
| 运行后 | `ResultSink`/`Exporter` | 0..N | 同步和导出已持久化事实 |

“可以绑定多个”不表示多个插件可以竞争修改核心状态。会改变调度结果的
Policy 必须返回 `Admit/Defer/Reject/Retry/Stop/Abort` 等受控 command，由 scheduler
统一校验不变式并 apply。

### 3.1 六个容易混淆的概念

| 概念 | 负责什么 | 不负责什么 |
|---|---|---|
| Phase | Run/Trial 的固定阶段，如 prepare、steady、drain | 不选择具体实现 |
| State | Request/Session 在某一时刻的唯一状态 | 不作为插件注册表 |
| Hook Slot | 主流程允许替换或追加行为的强类型契约点 | 不是字符串事件名 |
| Plugin | 绑定到某类 Slot 的实现及 metadata | 不直接拥有主流程 |
| Command | Policy 请求 scheduler 执行的受控状态改变 | 不是已发生事实 |
| Event | command apply 或 I/O 完成后发布的 immutable fact | 不反向驱动核心状态 |

因此“所有阶段都绑定 Hook”应理解为：每个允许变化的阶段都有明确 Slot；没有变化需求的
固定步骤仍是普通主流程代码。存储也要分开看：SQLite repository 是唯一事实落点，额外
同步/导出才是可多绑定的 sink/exporter，不能让多个存储 Hook 竞争定义事实语义。

### 3.2 Run 与 Request 的阶段边界

Run/Trial 主阶段固定为：

```text
BOOTSTRAP -> PREFLIGHT -> PREPARE -> SELECT -> PLAN
-> WARMUP? -> STEADY -> DRAIN -> COMMIT -> POST_PROCESS -> CLOSED
```

Request 状态固定为：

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

请求前、请求中、请求后不是三个可任意写状态的回调。请求前由 middleware 包装 attempt；
请求中由 observer 做低开销观测；terminal 后由 error/stop policy 返回 command；事实最终由
subscriber 消费。真正改变 queue/session/request state 的只有 scheduler 的 command apply。

## 4. 数据集职责边界

Canonical 数据流是：

```text
source
-> format / DatasetReader
-> RawRecord
-> adapter / RecordAdapter
-> NormalizedRequest(ModelInput)
-> DatasetTransform (0..N)
-> workload-selected WorkloadBuilder
-> prepared SQLite snapshot
-> Selector
-> Orderer
-> bounded WorkloadCursor
```

### 4.1 `format`

`format` 只表示物理载体：JSON、JSONL、目录、CSV、XLSX、Parquet、Arrow、
HuggingFace streaming 或 synthetic-token。本地文件/目录默认使用 `auto`，严格根据
路径和后缀推导；不通过读第一条记录猜测语义。

### 4.2 `adapter`

`adapter` 只解释每条记录的语义。`openai-messages` 是 perf-benchmark 定义的统一
消息型 chat/多模态数据语义，不是 HTTP protocol 名称。同一内容可以存在
单个 JSON、JSON 数组、JSONL 或多文件目录中，仍使用同一 adapter。
文本、图片、音频或视频内容是 message content 的不同 part，不应因此增加
新 adapter。`/v1/chat/completions`、`/v1/responses` 或 `/v1/messages` 的线上
wire 差异由 ProtocolClient 处理，也不应反向改变 dataset adapter。Embedding、
rerank 不是 messages 语义，仍分别 normalize 为 `EmbeddingInput` 和 `RerankInput`。

这里还要区分“领域模型已能保留内容”和“线上协议已经完整实现”。当前
`openai-messages`/`ChatInput` 可以保留任意 JSON content part，OpenAI chat client 已验证
文本、远程图片和本地图片；`/v1/responses`、Anthropic 风格 `/v1/messages`、本地视频及
chat 内音频还没有各自完整的 encoder/decoder/media contract。新增这些能力应增加或扩展
ProtocolClient Plugin，不应增加 dataset adapter。独立音频转写当前使用 `AudioInput` 和
`openai-audio` protocol，这是与 chat multimodal 不同的任务类型。

Alpaca、GSM8K、HumanEval、MBPP、ShareGPT 等公开数据结构各自是 adapter 名称。
它们可以在内部复用 mapper/recipe，但 `recipe` 不是 canonical 配置层。内部、私有
旧格式不再进入运行时 adapter catalog，统一离线转换为 `openai-messages`。

### 4.3 `builder`

`builder` 不再由用户配置。请求型 workload 自动选择 `independent-request`；会话型
workload 自动选择 `conversation-trace`。Adapter 通过 capability 声明能否产生该
unit kind，组装阶段不匹配就失败。

### 4.4 Dataset 与 protocol

Dataset 不应按名称依赖 protocol。两者只在 Run 前通过 `ModelInput` capability 校验：

```text
adapter produces: chat | completion | embedding | rerank | audio
protocol accepts: chat | completion | embedding | rerank | audio
```

配置模型和主流程不保存 adapter/protocol 名称交叉表。adapter 的全部输出 kind 必须是
protocol 输入 kind 的子集，当前实现已使用 subset 校验。`time-replay` 已退役；历史 chat
使用 `openai-messages`，completion 使用 `openai-completions`，不能等到请求执行时才因
`ModelInput` 类型失败。

## 5. 本地数据与 HuggingFace

- 默认仍是加载本地数据文件或目录。
- HuggingFace 是可选的远程 source plugin，使用 `datasets.load_dataset(..., streaming=True)`
  逐条获取指定 dataset/split/revision，不是用 HuggingFace 来读普通本地 JSON/JSONL。
- `revision` 必须固定，否则同一配置无法复现。
- 用户直接配置 `[dataset.huggingface]`。内部生成的小 descriptor 只用于复用现有
  reader 接口和缓存指纹，不是用户必须维护的 manifest。

## 6. Manifest 的用途

Manifest 不是“另一份需要用户手写的数据集配置”。它是系统生成的追溯事实：

- effective config 和 hash；
- source fingerprint、reader/adapter/transform/builder 名称与版本；
- 输入、规范化、reject、unit 数量；
- selector/orderer、seed、选中 ID/hash 和顺序；
- controller/policy/protocol/middleware/observer/subscriber/sink/exporter 绑定顺序；
- 依赖指纹、内存边界和 runtime 信息。

它用于回答“这次到底用了哪些数据、算法和实现”，由程序产生并持久化。
`synthetic-token` 的生成描述文件是 source specification，应在文档中称为“合成数据源配置”，
避免与运行追溯 manifest 混淆。

## 7. 1 万条中选 1 千条的顺序

- `selector = "first"`：按 prepared `source_rank` 选前 1000 条。文件、目录内文件
  排序和内容不变时每次固定。
- `selector = "historical-earliest"`：按 `(historical_start_ns, unit_id)` 直接选择最早
  1000 条；缺少历史时间或可用数量不足时在 selection 创建阶段失败。
- `selector = "random-without-replacement"`：使用有版本的 stable hash 和 seed；
  source/config/seed/依赖不变时，选中集合固定。
- `orderer = "preserve"`：保留 selector rank；`historical-start-time` 按历史时间排已选
  unit；`random` 使用 seed 稳定重排。
- selection DB 保存每个 `unit_id` 和最终 rank，manifest 保存算法版本和 hash。

因此“选中哪些”由 Selector 决定，“以什么顺序发送”由 Orderer 决定，
不由 reader 内部隐式 shuffle。

目录的 `source_rank` 当前沿用重构前规则：取文件名中最长的连续数字串转成整数排序，
再以完整文件名破除平局。这个顺序可复现，但当数字串长度不一致时不等于文件名字典序，
也不保证等于记录内 `created_at`。例如用户提供的 9600 文件目录中，普通字典序第一条是
`202606161600...`，当前数字键排序第一条则是 `202606161751...`。因此如果业务语义是
“历史最早的 1000 条”，应使用 `historical-earliest` Selector；不能把 `first` 等同于
时间选择，也不能只在选完后用 Orderer 重排。

`DirectoryReader` 已将文件名索引和排序迁到临时 SQLite：目录扫描逐条写入，排序结果通过
SQL cursor 逐条消费，不再构造全量 `list[Path]`。排序键用“规范化数字长度 + 数字文本”
表示，因此既保持原有任意精度整数顺序，也不会受 SQLite 64 位整数上限影响。

## 8. 新增实现的开发方式

仓库内置扩展应保持“单独文件 + 强类型实现 + 装饰器注册 + 契约测试”：

```python
@reader_plugin("xml", version="1")
def build_xml_reader(dataset): ...

@adapter_plugin(
    "my-public-dataset",
    version="1",
    input_kinds=("chat",),
    unit_kinds=("independent",),
)
def build_adapter(dataset, workload): ...
```

新增 Reader/Adapter 不应修改 dataset prepare、sampling、engine 或 protocol 主流程。
当前只支持仓库内建注册；仓库外 Python entry point discovery 尚未实现，不应在文档中
宣称已支持动态第三方插件。

## 9. 当前实现对齐表

| 能力 | 状态 | 说明 |
|---|---|---|
| `format + adapter` canonical 配置 | 已实现 | recipe/builder 只作旧配置边界转译 |
| 本地 format 自动推导 | 已实现 | 未知后缀或不存在路径显式失败 |
| HuggingFace streaming | 已实现 | 必须固定 revision；不代替本地 reader |
| Directory 稳定读取 | 已实现 | 临时 SQLite 外存排序，顺序可复现且兼容旧任意精度数字键 |
| Dataset/Protocol capability 校验 | 已实现 | 已按 ModelInput kind 解耦名称，并要求 adapter 输出集合被 protocol 完整覆盖 |
| Reader/Adapter/Builder Registry | 已实现 | 内建装饰器注册 |
| Selector/Orderer Registry | 已实现 | 选择和供给顺序已分离 |
| DatasetTransform Registry | 已实现 | composition 保留全部冻结 binding，按顺序构造并执行 0..N 个 transform；binding manifest 进入 prepared cache key |
| Controller/Policy Registry | 已实现本轮范围 | 已删除具体类型路由；独立 workload 共用 scheduler snapshot/command driver，并冻结 `always-admit` 默认策略 |
| 会话统一 scheduler | 已实现 | fixed-active-sessions 和 session-request-rate 共用 active/ready/thinking/task/timer/pending 状态与操作 |
| Session admission command | 已实现 | Policy 读取 immutable snapshot，返回 AdmitSession/DispatchReadySession/DeferSession，scheduler 校验后 apply |
| Middleware/Observer/Subscriber | 已实现分类 Slot | 顺序、criticality 和 binding 已冻结，热路径有契约测试 |
| Sink/Exporter Registry | 已实现 | Run 只冻结实际配置；每次 export/sync 将 plugin/version/config/status/artifact 追加为独立 post-process execution |
| 唯一 bootstrap/freeze 入口 | 已实现 | application 统一装载、校验 catalog 完整性并冻结；分类 factory 保留在所属模块 |
| 冻结的完整 `ComponentGraph` | 已实现本轮范围 | 已集中单/多绑定 cardinality，Run 路径不再二次 resolve；资源 close lifecycle 由 application 管理 |
| Request 显式状态机 | 已实现 | AdmissionPolicy 读取 immutable snapshot，返回 Admit/Defer/Reject；scheduler 校验 request identity、绝对 due time 与 Trial boundary 后逐步转换 |
| 仓库外插件 discovery | 未实现 | 只在出现真实需求后增加 entry points |

## 10. 下一步实现顺序

### 10.1 已确认并实现的决策

1. `time-replay` adapter 已退役；历史 chat/completion 分别使用 `openai-messages` /
   `openai-completions`，回放行为只由 workload/selector/orderer 表达。
2. retry 复用 Logical Request 的 `request_id`，每次执行生成新 `attempt_id`；headline total、
   throughput 和 goodput 按 Logical Request，attempt/retry 和 send rate 独立统计。
3. reject 计 offered/rejected、不计 HTTP failed；defer 非终态，Trial 边界仍待处理时为
   expired；无 request 可 admit 的 permit 单独计 unmet permit。
4. Run manifest 冻结不变；每次实际 export/sync 追加独立 post-process execution，失败后
   重试保留两条历史。
5. 数据集 reader/adapter/transform/builder 由一个 `ResolvedDatasetPlan` 权威解析，
   `prepare_dataset` 只执行冻结 binding，不再次推断 format、unit kind 或 builder。
6. 新建 SQLite 使用一个 canonical schema；不兼容的非空结果库在任何修改前失败，
   本版本不支持历史结果库原地升级。同步 execution 与 Run/Trial 投影一起事务性写入 MySQL，
   canonical 本地 SQLite 在成功或失败后均保留。
7. canonical schema v5 精确校验完整 DDL，并以 `arrival_facts` 保存 Unmet Permit；七类
   demand/execution 计数作为独立 metric points 进入本地报告、导出和远端投影。
8. PluginBinding 对嵌套 JSON 值递归冻结；ResolvedDatasetPlan 冻结所有组件构造参数；
   export/sync execution 只能从 running 单向终结，sync 缺少 frozen sink 时不创建占位事实。

仓库外 Python entry point discovery 不属于当前缺陷；只有出现真实的包外插件需求时再启用。
Run scoped client/store 继续由 application 的单一事务边界管理，在出现第二个资源所有者或
实际泄漏问题前，不额外增加只转发 `close()` 的浅模块。

### 10.2 实现顺序

1. 将会话 terminal/readiness/think timer/finish/fail 状态操作继续收口为
   typed command，保持现有 fake clock 契约和会话内严格串行。
2. 出现真实仓库外扩展需求时，在现有统一 bootstrap 的 discovery 阶段增加
   Python entry points，仍然在 ComponentGraph 构建前冻结。

共享会话主线、独立请求 command driver 和第一层 session admission command boundary
已完成。后续应继续收口命令应用点，不重新分裂 scheduler。fake clock 和现有行为契约
必须在每一步保持通过。当前已持久化 retry 和 admission terminal 事实；Defer 是由 policy
产生、按 absolute monotonic due time 重新评估的非终态，不为它新增无消费者的事实表。

## 11. 代码量门禁修订

旧门禁是在分类 Registry、ComponentGraph、capability 校验和 binding manifest 引入前
制定的。这些显式装配代码是本次蓝图收口的必要成本，因此门禁已修订为紧贴
本轮加入 command-driven request admission、canonical schema verification 和 durable
Post-process Execution 后，新上限为：production 9250、core+engine+application 2600、
datasets 2500、protocols 700、results 1600、config+canonical CLI 730、单文件 460 AST
规范化行。实测分别为 9169、2549 和 1548，核心新增合同只保留约 50--80 行余量。

这不是取消“防抽象通胀”约束。门禁只留少量余量；下一阶段如继续扩展请求
command loop，必须同时收缩旧的直接状态修改路径，不能只叠加 command 类
而保留另一套写入主线。
