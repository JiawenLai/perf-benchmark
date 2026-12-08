# 八阶段 LLM 基准内核

## 固定数据流

```text
loader -> normalization -> selector -> PreparedCorpus
                                      -> scheduler -> executor
                                                   -> metrics -> saver -> exporter
```

八个 Stage 都必须显式配置。其中前七个 Stage 各选一个 Plugin；Exporter Host 固定
先执行 console，再按配置顺序执行零个或多个附加 Exporter。每个 Stage 是一个深模块：公共 Host 固定该阶段不允许随实现
变化的生命周期、测量、资源和数据不变量，Plugin 只替换业务策略。

| Stage | Plugin 的变化轴 | Host / 公共 runtime 固定的不变量 |
| --- | --- | --- |
| loader | 打开具体数据源并返回 `RawBatchSource` | schema 一致性、保留列冲突、全局 `source_order`、单次消费、逐 batch `to_thread`、取消与关闭 |
| normalization | 将 raw batch 映射为 `TurnDraft` | Draft/Token 校验、正文序列化、BlobStore、tokenizer、canonical schema、线程边界 |
| selector | 返回最终顺序的 Arrow row indices 和诊断 | indices 范围/唯一性、Session/Turn 完整性、最终 ordinal、counts、selected schema |
| executor | 构造协议请求并解释响应、usage、完成标记和 continuation | typed Attempt 交接、prepare/execute/release、session/runtime close；Rust HTTP 传输、反压、读取打点与协议解码 |
| scheduler | 组合 `TrialPlan`、负载模型和 Turn 决策 | typed Trial host、绝对时间时钟、ready/pending queue、admission、worker、retry、stop/drain 和 facts |
| metrics | Backend 计算公式、窗口和 comparison 聚合 | 8,192 队列、单 owner thread、批处理、身份校验、结果发布和失败传播 |
| saver | 同步消费 immutable records 的存储 Backend | `SaverRuntime` snapshot、8,192 队列、单 writer、事务/flush/finalize/close、过载失败与部分结果 |
| exporter | 每个实现只通过 `ResultReader` 派生一类展示 | 必选 console、附加列表顺序执行、校验 `ExportResult`、登记 artifact、发送固定生命周期事件 |

正式契约按 Stage 拆在 `perf_benchmark/pipeline/contracts/{loader,normalization,selector,executor,scheduler,metrics,saver,exporter}.py`，
跨阶段不可变事实在 `facts.py`，结果读取视图在 `results.py`；稳定名称统一由
`perf_benchmark.pipeline.contracts` 导出。八个接口按各自变化轴设计，不建立泛化的
`Stage[I, O]`。

## Plugin 注册与配置选择

Plugin 使用
`@register_plugin(stage=..., name=..., description=..., settings_parser=...)` 在实现旁直接登记。
装饰器创建包含 `settings_parser + factory` 的不可变 `PluginSpec`，返回原 class/factory；
不包装执行方法、不创建运行实例，也不将名称等元数据重复附加到 Plugin 类或实例。
`settings_parser` 必须拒绝未知字段并返回类型化或已规范化的值。Registry 深度冻结解析结果，
再把同一个值传给 factory，形成不可变 `StageBinding(spec, settings, plugin)`。

`plugins.create_registry()` 内的显式导入触发登记，再浅拷贝默认目录供 Coordinator 使用。
每个副本独立持有 `(stage, name)` 字典并共享不可变定义；修改或替换一个副本不影响其他
副本或默认目录。导入列表定义可用实现，前七个 Stage 由 `pipeline.<stage>.plugin/settings`
单选；`pipeline.exporter.plugins` 只声明附加导出器，console 由 Host 强制绑定。Coordinator 在创建
Run、Hook dispatcher、BlobStore、数据库和网络资源前，先解析、冻结全部选择，
再统一构造 binding；任一选择或配置错误都不会留下外部资源。
未选中的实现仍被导入，但不会创建 Stage 运行实例。

`StageRegistry.register()` 是同一个装饰器接口，重复键默认报错；测试在独立 Registry 上
显式使用 `replace=True` 替换实现。默认目录在启动导入阶段登记，运行期间不修改；不提供
自动发现、类路径配置、别名、热重载、第二套 Args registry 或导入失败 fallback。Hook 注册机制
独立于此接口。

## 扩展局部性与纵向变更

在同一公开契约下增加仓内实现，改动面必须局限于插件目录、`plugins/__init__.py` 的一行
显式 catalog 导入、插件测试和可选示例。核心不得导入具体 Plugin，具体 Plugin 不得相互导入；
两个以上实现复用，或承载生命周期/测量不变量的代码，应进入 `pipeline` 或 `runtime` 公共底座并
计入核心行数。

只有以下变化允许形成 contracts → runtime → metrics → schema/reader 的受控纵向改动：

- 新增或改变 `Run -> Trial -> Session -> Turn` 的领域事实；
- 改变资源所有权、状态转换、取消、retry、drain 或 exactly-once close/release 等生命周期；
- 改变测量时间点、公式、单位、统计分母、窗口或 unavailable 语义。

协议字段、数据集格式、选择规则、负载组合、存储介质或展示样式在现有契约能表达时，属于单
Stage 的局部变化，不应让其他 Stage 解释插件 settings 或字符串参数键。

## Preparation

Loader 不理解 Session、Turn 或 `created_at`，也不排序。同步 Dataset reader 每次通过一次
`asyncio.to_thread` 拉取一个 HF batch；没有跨 batch 的 loader 队列或字节预算拆批。

Normalization 每次在线程中处理一个 batch。它逐条构造请求正文并直接调用
`BlobStore.append(bytes)`，Arrow 输出只保存 offset/length 和 token、时间等 metadata：

- `NORMALIZED_SCHEMA` 包含 `session_id`、`turn_order_key`、`created_at` 和 PayloadRef 字段；
- ShareGPT 将对话 list 下标映射到 `turn_order_key`；
- OpenAI Messages 在 multi-turn 模式下用 `token_name` 分组，并把 `created` 映射为微秒排序键。

Selector 负责真正执行排序和选择。`token-length` 按完整 Session 过滤；`created-turns` 按
`(created_at, source_order)` 精确选择 N 个 Turn，并要求每个入选 Session 都是从 Turn 0
开始的前缀。Selector 输出 `SELECTED_SCHEMA`，其中 Session 连续且最终 ordinal 已生成。

Coordinator 完整消费 normalized metadata 后才调用 Selector。metadata 允许随 Turn 数线性增长，
因为它不含正文。选择完成后 normalized batches 立即释放；`PreparedCorpus.prepare()` 在线程中把
selected rows 一次性解码、校验为不可变 `SessionPlan/TurnPlan`，随后也释放 selected batches。

## BlobStore 与 PreparedCorpus

BlobStore 在首次准备时是 append-only 临时存储，缓存命中时直接绑定已发布文件的只读 mmap：

```text
append(bytes) -> PayloadRef(offset, length)
seal()         -> flush + read-only mmap
view(ref)      -> memoryview
close()        -> close mmap and temporary file
```

它没有异步 writer、response writer、temporary writer、per-session release、分块协议或 `fsync`。
文件数量不是外部契约；首次构建使用系统临时文件。请求和 recorded response 可以位于同一 blob。
完整准备成功后将 selected Arrow metadata 与 sealed 正文原子发布为设备本地缓存。不同 Run
命中时不重新规范化或计算 token，分别打开自己的只读 mmap；close 只关闭当前句柄，不删除
共享缓存。缓存身份、失效和生命周期见[跨 Run 准备缓存](prepared-input-cache.md)。

`PreparedCorpus` 是 preparation 的公开边界，持有 sealed BlobStore 和不可变 plans。每个 Trial
从同一组 plans 获取可重放的 `SessionStream`，在 Scheduler 取值时才构造当前轻量
Session/Turn。`on_exhausted=cycle` 只复用 plan 与 `PayloadRef`，生成新 ID、连续 ordinal 和 cycle
metadata，不复制正文；`error` 能预判不足时在 Trial 启动前失败，运行中耗尽则先
drain 已接纳工作再失败。嵌套 metadata 深复制，正文始终只由 `PayloadRef` 引用。
正常、取消和失败路径都由 PreparedCorpus 独占 BlobStore 的关闭。

Run 和 Trial 通过标准库 `AsyncExitStack` 管理已获取资源。业务 finalize 和资源 close 分离；
每个资源只登记一次关闭动作，提前关闭会消费该动作。清理异常不能覆盖原始业务失败。
Trial 持有 runtime、collector 和 SessionStream；Run 持有 MetricsRuntime、SaverRuntime、Hook
dispatcher 与 PreparedCorpus。没有通用 `StageContext`：Loader、Normalization、Selector、Executor、
Scheduler、Metrics、Saver、Exporter 各自只接收冻结的窄 Context。Plugin settings 在构造时注入，
Context 不携带 settings；`RunContext` 只保存已绑定 Stage 和公共运行服务，不保存供任意 Stage
读取的原始 Run config。TrialContext 直接持有本 Trial 的 recorder，不通过 RunContext 转发。

## 执行内存与多轮历史

Scheduler 配置 `max_concurrency=C` 时，ready window 容量为 C；Executor 的执行中与
后台清理中正文共用 `2 × C` 个资源名额，另有最多 C 个 ready body，因此峰值发送工作集约为
`3 × C × request body`。响应结果交付后立即释放调度并发名额；正文资源名额仅在原生 buffer
lease 释放后归还。资源额度耗尽时，新 Attempt 在开始前异步等待，不延迟已完成结果。
有并发上限的负载还在新 Attempt 准入前检查 Metrics writer 的容量余量；该检查仅在队列
积压时异步等待，已完成 Attempt 的事实提交继续使用原有满队列即失败的可靠路径。
无 Scheduler 并发上限时不创建隐式 semaphore，ready 容量为 `max_pending_requests`，实际
in-flight 与后台清理正文由 rate 和服务时间自然决定，没有严格内存峰值保证。没有更前置的正文预取层。

Executor 将 BlobStore 的 mmap slice 直接放入 `PreparedBody.segments`，由 HTTP socket 反压发送，
不会先拼成一个完整 Python `bytes`；Rust 通过导出缓冲租约共享当前请求正文，不额外复制完整正文。recorded continuation 从 BlobStore 读取；live continuation
只保存在当前 Session 执行的私有字典中，Session 成功、失败或取消后立即清空。

`Turn` 不保存 response body 或 response PayloadRef。`AttemptInput` 是 runtime 的冻结输入，
`PreparedAttempt` 是 preparation/release 交接对象，`AttemptResult` 返回独立请求事实以及可选的 live
continuation bytes；ExecutionEngine 收口 exactly-once release、session/runtime close 和 continuation，
Metrics 处理事实。snapshot/live 正文组装在后台 worker thread 中完成，
不会与正在收流的 event loop 竞争同步 JSON 工作。

## Typed Trial 与 Scheduler

Scheduler 通过冻结 `TrialPlan` 打开 Trial。`TrialPlan` 明确保存 `StopPlan`、`ResourceLimits`、
`LoadProfile`、可选 `ComparisonPoint`、`RepetitionPlan`、request parameters 和 metadata。
`trial.before_start` 只生成新的 `EffectiveTrial`，仅允许修改 name、metadata 和 request parameters；
ID、load profile、资源限制和 comparison 不可改。Trial 结束时 Host 生成 `TrialFact`，其中的
`TrialSchedulingFact` 明确保存 offered/admitted/completed 数量、drain duration、demand exhaustion
和终止原因。Metrics、Saver 和 Exporter 不再从 Scheduler 参数字典解释这些语义。

`contracts.scheduler` 正式声明 `SessionAdmission`、`AttemptGate` 和 `TurnStrategy`；公共
`pipeline.scheduling` 实现绝对单调时间 `RateClock`、有界 gate/worker、retry 和 stop/drain。
具体 Scheduler 只组合负载模型。

全局 `retry` 和 `cancel` 独立选择概率模型，目前仅支持 `constant` 固定概率，公共
`pipeline.scenarios` 校验配置并按 Session/Turn 序号抽样；不改变数据集、Normalization 或 Hook 权限。
重发允许成功或可安全重试的失败 Attempt，使用原 Turn 输入和进入 Turn 前的上下文；取消
不会触发重发。各 Attempt 的事实独立保留，最终 Attempt 决定 Turn 状态和主指标。
取消阈值支持固定输出事件数、均匀整数范围或首个输出后的固定时间；抽样在收流前完成。
完整配置、seed 与重放语义见 [Plugin runtime 的全局概率重发与取消](plugin-runtime.md#全局概率重发与取消)。

Scheduler Plugin 有六个显式实现。前四个组合开环/闭环负载；后两个按来源时间或依赖图重放，不配置 retry 或 cycle：

`turn-*` 面向独立 Turn，每个输入 Session 必须恰好包含一个 Turn；`session-*` 面向完整会话，允许一轮或多轮，内部 Turn 严格串行。两类 Scheduler 都保留 Session 领域层级，不自动拆平数据。

| Plugin | 核心配置 | 语义 |
| --- | --- | --- |
| `turn-closed-loop` | `max_concurrency` 正整数 | Session 并发等于 Attempt 并发；`sweep.values` 与 `repetitions` 产生严格串行 Trial |
| `turn-open-loop` | `request_rate`、`max_pending_requests`、可选 `max_concurrency` | Session rate 等于 request rate，到达不等待请求完成 |
| `session-closed-loop` | `max_active_sessions`、`max_concurrency` | 同时维持 S 个 Session，全局最多 C 个 Attempt，同 Session Turn 严格串行 |
| `session-open-loop` | `session_rate`、`request_rate`、两个 pending 上限，两个并发上限可选 | Session 和 Request 使用独立时钟，后续 Turn 仍服从因果关系 |
| `trace-timeline` | `max_concurrency`、`max_pending_requests`、`time_scale`（默认 1） | 按来源时间戳回放独立单轮请求；不重试、不循环 |
| `trace-causal` | `max_active_sessions`、`max_concurrency`、`max_pending_requests`、`time_scale`（默认 1） | 按来源依赖图预约并回放；不重试、不循环。AgentX 子代理是 SPAWN，sticky 用自己的 `correlation_id` |

`trace-causal` 的 `parent_correlation_id` 只标明直接父分支。SPAWN 把 sticky 登记在子会话自己的 `correlation_id`，不调用 `register_child_routing`；首轮可以跟随仍在的父 entry，之后钉住该 worker，父结束后也保持。FORK 共享父 entry。`join` 只记录父是否等待（SPAWN_JOIN 或异步），JOIN 不是 FORK。`max_concurrency` 是 sticky worker 数。详见 [生产 Trace](production-traces.md)。

开环/闭环默认不配置 `stop`。Selector 完成后，Trial 把实际选中的 Session 数 M 解析为
`stop: {session_count: M}` 并持久化 `stop_source: selector`；每个 plan 只调度一次，此时不配置、
也不持久化 `on_exhausted`。闭环在 Session 完成后立即补位，开环按 Session rate 产生这 M 个到达；
Comparison/repetition 的每个 Trial 都重放这份选择结果一次。

显式配置时，`stop` 必须且只能选择 `session_count` 或 `duration_s`，并同时显式配置
`on_exhausted: cycle|error`；单独配置 `on_exhausted` 立即拒绝。duration 到期后不再产生新
Session、Turn 或 retry；已 offered Attempt 继续准备、准入和完成，未完整对话的 Session 以
`cancelled/duration_elapsed` 结束。
已执行 Attempt 事实不回退，未执行 Turn 保持 pending 且不持久化。

Open-loop 的 constant/Poisson 都使用单调时钟的绝对累计目标点，第一个到达位于
`t0`。客户端落后时保留绝对目标点并记录 lateness，不从当前时间重排；多个过期目标可能相邻补发，必须结合队列与负载资格读取。
已 offered 但被并发上限挡住的 Attempt 保留 ticket 和排队时间；retry 是新 Attempt，
重新经过 request rate、prepare 和 concurrency admission。
`actual_session_rate` 与 `actual_request_rate` 使用观测到的首末到达间隔
`(n - 1) / (last - first)`，不把响应 drain 混入到达率；少于两个到达点时标记 unavailable。
完成吞吐仍由 `workload_rps` 表达。

## 请求接收与解析

五个 HTTP 协议每个 Trial 使用当前协议的独立 Rust 执行进程。Python 保留请求构造、Scheduler、ExecutionEngine、
Metrics 与 Saver；Rust 公共 Host (`runtime/http/rusthttp`) 拥有 Hyper 连接池、请求发送、原始 bytes
时间戳、SSE framing、取消和清理，具体协议 crate 拥有 Decoder。PyO3 扩展与 Python 运行在同一进程。

Python 的 PreparedBody 分段通过只读 buffer export 交给 Rust，Bytes owner 保持导出对象及 mmap 存活。
仅接收不可变 bytes 与 sealed BlobStore 分段，不建立 IPC 正文副本；admission 与 ready window 保持不变。
取消时 Rust 终止并等待对应连接任务，释放全部正文引用后返回结果。SessionRunner 继续独占 continuation；
SQLite 和日志不保存响应正文。可捕获的任务失败使 Run 失败，进程级崩溃不具备隔离保证。

Rust 在取得 HTTP body bytes 后立即打点，再解析 SSE/JSON；gzip 在传输库解码。
macOS 使用 CLOCK_UPTIME_RAW，Linux 使用 CLOCK_MONOTONIC（nix）；Windows 使用 windows-sys QPC。
与 Python perf_counter_ns 共用时钟，prepare 时三次直接调用验证同源，不校准偏移。
时间表示应用读取 bytes，不是网卡或内核收包；Rust 的调度、缓冲和前序解析仍可能推迟下一次读取。
当前事件的 TTFT/ITL/TPOT/E2E 不包含随后发生的解析、Python 结果转换、Hook 或数据库处理。
按输出数和首输出后延迟的 AttemptPlan 在 Rust 内触发、决策和施加；外部取消保留 Python 决策时间及 Rust
实际施加时间。Engine 继续拥有 result_ready_ns 和最终领域状态。

Rust SSE framer 支持 BOM、CR/LF/CRLF、多行 data 和分片，只在空行处分发，EOF 丢弃未完成尾部。
单个 SSE 事件没有固定字节上限。接收缓冲随当前事件大小增长，请求仍受超时与取消控制。
OpenAI 只消费 data，不执行 SSE 自动重连；重试仍由 Scheduler 决定。

协议错误只返回安全类型，不输出原始 data、JSON 摘录或上游 error 对象。

每次 Attempt 的 `ResponseTrace` 与不可变标量快照一起提交 Metrics。Turn 终态复用最终 Attempt
的事实；请求公式只有一份实现，之前失败的 Attempt 不混入最终 Turn 的延迟分布。Metrics owner thread 通过 Python 函数派生请求标量与 ITL，向 DuckDB 追加聚合输入，随后释放
原始 samples；只保留窗口、分布和 comparison 真正需要的列。event loop 不执行 JSON serialization、
指标公式或数据库语句。`request.started`、首输出与 usage Hook
在网络测量结束后按原始 `at_ns` 分发。逐 chunk Hook 已删除。
输出样本为不可变的 `(received_ns, delta_chars, output_components)` 整数 tuple；事件序号是数组下标。不使用每条都要被 GC
跟踪的 tuple 子类。生产代码不关闭 GC、不修改 GC 阈值，接收打点位置保持不变。

聚合使用 DuckDB 内存连接与临时表，通过 `memory_limit` 和 `temp_directory` 管理可溢写状态；
该限制不是进程 RSS 硬上限，复杂聚合仍可能因内存不足失败。
不为可丢弃的中间数据支付持久化 WAL 提交成本。SQLite 的事务提交和耐久性设置不变。
这一选择复用 [DuckDB 临时表与溢写能力](https://duckdb.org/docs/current/sql/statements/create_table#temporary-tables)，
不将所有聚合数据无上限留在 Python 内存中。

## 响应测量合同

`RequestMeasurements.response_mode` 明确区分 `stream` 与 `non_stream`。Chat/Completions 流式响应必须收到完整的
`data: [DONE]` SSE 事件；Responses 则使用与原生 status 一致的终态事件，不要求额外 DONE。
在所属协议终态之前 EOF，即使已有输出或 finish_reason，也判为失败并保留完整事件产生的部分 trace 和 usage。
收到协议终态即关闭响应，不等 HTTP EOF，也不处理后续数据。非流式继续以最后一个正文 raw chunk 作为完成时间。

Responses 的 `completed` 是成功；`incomplete` 仅在原因明确为 `max_output_tokens` 且 `error` 明确为 null 时作为预算耗尽成功，
与 Chat 的 `finish_reason=length` 同口径。vLLM 记录过的同一预算终态用 `response.completed` 包装嵌套 `status=incomplete`、
`reason=max_output_tokens`，并且 `error` 字段缺席。解码器只把这一包装认作上述预算成功：`finish_reason` 仍是原生 `incomplete`，
缺席 `error` 保持 `response_error=None`，显式 null 仍是 False，两者不写成同一个值。对齐的 `response.incomplete` 若缺席 `error`，
即使原因是 `max_output_tokens`，仍是 `ResponseIncomplete`。其余 incomplete 为服务失败 `ResponseIncomplete`，`failed` 或非 null error 为
`ResponseFailed`；两者不可重试。缺少终态是可重试的协议错误 `IncompleteResponse`，其余事件/status 矛盾是 `ProtocolError`。
矛盾事件仍保留已通过类型校验的非负 usage 和既有结构化终态字段；不生成新的输出事件，也不进入成功人口。
`finish_reason` 保留原生 status；`incomplete_reason`、`response_error` 和 `response_error_code` 保留原因、错误是否报告及安全结构化 code，
不保存错误 message。缺失 error 与明确 null 分别为 None 与 False，非 null 为 True。预算终态进入成功人口，
包括成功率、成功 cohort 的均值与吞吐；已观察 reasoning usage 保留，但非文本 TPOT/prefill/decode 仍不可用。

事件时间取最早足以确定终止空行的 `ReceivedChunk.received_ns`：跨块事件使用完成块时间，
同块完成的多个事件共享时间，CR 到达即构成合法行结束，随后 LF 不重复结束。解析线程不得
重新打点。成功的流式 `response_completed_ns` 使用完整协议终态事件时间，而不是 EOF 或解析完成时钟。
异常／取消保留既有的请求终止打点，结合失败／取消终态使用，不表示协议成功完成；失败请求仍使用真实终态参与统计。
这修正了旧实现按 data 单行提前发布及接受不完整尾部的行为，保留原有延迟公式与单位。

`output_event_count` 只统计组件掩码非零的输出事件。Chat 与 Responses 共用
content / reasoning / tool / refusal 四位。Chat 与 vLLM #62341
（`dcf8158cdc`）一致：truthy 的 content、reasoning、tool_calls、function_call，
以及 `content` 为 `""` 且没有 `role` 的 token，各算一次。role + 空 content、空
reasoning、空 tool_calls（`[]`）、空 delta、usage、finish、ping 和 `[DONE]`
不建立输出事件。非空 `reasoning_content` 与非空 refusal 仍算。Responses 的
`reasoning_text.delta` 与 `function_call_arguments.delta` 同样算。PyPI
`vllm==0.32.0` 和 vLLM `rust/src/bench`（止于 2026-10-06）仍把 content-free
的 `choices` 帧算进去。

时间点都是客户端时钟。`request_ns` 是请求发出。输出事件时间是传输层交出、并完成该 SSE
事件的 raw bytes 接收时间，早于 JSON 解析、Hook 和数据库。

- `ttft = first_output_ns - request_ns`。公开单位 s。role、空 delta、usage、finish、ping
  和 `[DONE]` 不开始 TTFT。`content: ""` 且不含 `role` 的 token 会开始 TTFT。
- `itl` 的每个样本是按数组顺序相邻的输出事件接收时间之差。公开单位 ms。source 为
  `protocol_output_event`，diagnostics 固定写入 `itl_contract=output_event_interval`。
  它是输出事件间隔，不是 token 间隔；同一 raw chunk 内的多个事件允许产生 0 ms ITL，
  不另作修正。
- `tpot = (last_output_ns - first_output_ns) / (completion_tokens - 1)`。公开单位 ms。
  分子是首个到最后一个输出事件，等于 `time_to_last_output - ttft`，不是
  `e2e - ttft`。分母是服务端 completion tokens 减 1。仅在流式、completion tokens 大于 1、
  至少两个输出事件且首尾时间严格递增时可用。
- `e2e = response_completed_ns - request_ns`，表示完整协议请求结束。公开单位 s。
- `time_to_last_output`：流式使用最后输出事件，非流式使用完整 body 到达；
- `response_drain`：仅流式可用，为协议结束减最后输出；
- 非流式的 TTFT、TPOT、ITL、prefill/decode throughput 均 unavailable，reason 为
  `non_streaming_response`。不把非流式 TTFT 写成 E2E，也不把单 token 的 TPOT 写成 0。
  usage 缺失保持 `usage_not_reported`，不用本地 tokenizer 或事件数填造 token。

vLLM bench serve 与 SGLang bench_serving 把 TPOT 写成 `(latency - ttft) / (output_tokens - 1)`。
代数形式相同，`latency` 的结束点不同。名称不能单独对齐。对照表、goodput 和吞吐分母见
[服务压测指标对照](serving-benchmark-metrics.md)。

2026-10-18 复核的 vLLM `main`（`da9134bc`）把 E2EL 定义成最后一个 `choices` 帧减请求起点，usage 与
`[DONE]` 不推进该时钟。文本首尾帧与这些 `choices` 帧重合时，本项目 TPOT 已经等于
`(E2EL - TTFT) / (completion_tokens - 1)`。把协议 E2E 代入该式会把 `response_drain` 算进 TPOT，
偏离当前 vLLM，也改写上面锁定的文本跨度。主公式因此保持不变。Chat streamed output 已按
#62341 排除 content-free 帧；PyPI `vllm==0.32.0` 与未更新的 `rust/src/bench` 仍计入。这些帧没有
单独时间戳，不在本契约里用 E2E 代替 vLLM E2EL。

测量契约为 `standard-window-v15`。Chat 在合法 `stop` 和完整 `[DONE]` 后允许零输出成功，保留 usage，不补造输出样本。合法单 choice/text、finish、完整 DONE 和固定 usage 都通过的零输出 Completions 流进入成功人口，不生成输出事件或首末输出时钟；缺少终态仍失败。
Rerank 同时验证 vLLM/Cohere 对象与 SGLang 原生数组，保持预期数量、索引与分数排序校验，拒绝分数字段歧义和位置数组；未报告 usage 保持未知，非文本响应不生成文字输出事件。
v13 明确的 Responses 预算终态成功人口和空成功 request-start cohort token 均值 unavailable/no_samples 语义继续保留，
保留失败 usage 与空成功 completion cohort 的 token 总和零。v12 的 load 计划、可靠起点、精确 hold 与流量/首输出边界占用及传输延迟公式不变。
v11 的 Session 到达滞后资格继续保留；见 [SLO 负载资格](sweep-slo.md)。v9 增加 Effective/Active 时间加权吞吐和
`effective_latency`。v10 把输出事件收成 Chat 与 Responses 共用的组件掩码，
TTFT / ITL 的成员因此包含 reasoning 与工具参数增量。TTFT、ITL、TPOT、E2E 的单位与分母仍与 v8 相同，
SQLite schema 是 24，三个终态标量通过既有 request extension 保存，不增加物理列。公开 TTFT/E2E（含 Session 首轮/后续轮 TTFT 和 effective_latency）使用 s；
TPOT/ITL 及其他延迟使用 ms，token 吞吐使用 tok/s。原始时间戳仍为 ns。
SLO 阈值支持带单位值，见 [sweep-slo.md](sweep-slo.md)。

## Window cohort

所有窗口均为半开区间 `[start, end)`，不再要求请求完整落在窗口内：

- offered 按 `offered_ns`；
- admitted、成功率、延迟和每请求分布按 request-start cohort，允许在窗口外完成；
- mean_input_tokens/mean_output_tokens 按成功 request-start cohort 计算，要求该 cohort 的 usage 全部报告；空成功 cohort 不定义均值，非空缺 usage 为 usage_not_reported；
- workload RPS、token totals 与 token throughput 按成功 response-completion cohort；
- Session duration/成功率按 session-start cohort，sessions completed/failed 按 completion cohort；
- concurrency 与 active sessions 继续按窗口积分。
- Effective/Active 吞吐按阶段区间与窗口的重叠积分，不按 request-start cohort。
  Prefill 是 `[request_ns, first_output_ns)`，decode 是 `[first_output_ns, last_output_ns)`。
  Effective 的分母是整个测量窗口；Active 的分母只保留该阶段并发大于 0 的时间。
  容量规划用 Effective，阶段峰值用 Active。逐请求算术平均不改。
  `effective_latency` 仍按 request-start cohort，等于 `response_completed_ns - offered_ns`。

全窗口是 `overall`。稳态窗口 `steady_occupancy` 是 in-flight 达到
`ceil(metrics.steady.min_ratio × target_concurrency)` 的最长连续时段；`min_ratio` 默认 0.95，
最短段长默认 1 秒。四个普通 Scheduler 使用 `load: {ramp_up_s, hold_s}` 定义爬坡和保持，与 stop 互斥；从资源准备完成后的实际调度 t0 计算边界。hold 独立于占用稳态窗口，完整性和负载资格另判。样本建议不少于 `5 × target_concurrency`，不足不改变小 fixture 的 Run 成败。详情见
[稳态压力与统计窗口](steady-state-pressure.md)。

Standard Metrics 的可选 `goodput.rules` 对 request-start cohort 中每个成功请求执行
TTFT/TPOT/E2E 联合 AND 判定。`goodput_qualified` 为合格数，`goodput_rate` 为合格数除以
窗口时长，`goodput_percentage` 为合格数除以该 cohort 的 admitted 数；失败、取消和必需
指标不可观测均不合格，但不从分母删除。`goodput_rate` 与 vLLM bench serve 的 request
goodput（达标请求数 / 压测时长）同形；百分比分母、单 token TPOT 和窗口边界仍不同，见
[服务压测指标对照](serving-benchmark-metrics.md)。

`perf-benchmark run --goodput ttft:<ms> tpot:<ms> e2el:<ms>` 另写 `serving-goodput-v2`：
`request_goodput`、`output_token_goodput`、联合 `slo_attainment`，以及各目标的达标比例和
conforming / determined 计数。失败计入未达标；取消排除；成功请求缺少某项测量时只退出该项和联合分母。
未传 flag 时这些指标不出现。它不改上面的 `goodput.rules`，也不改 TTFT / ITL / TPOT / E2E 公式。
人口见 [serving-benchmark-metrics.md](serving-benchmark-metrics.md)。

请求吞吐 `workload_rps` 与 token 吞吐使用成功且在窗口内完成的 Turn，分母是该测量窗口时长。
vLLM / SGLang bench 的 request throughput 使用成功数除以整段 benchmark 墙钟，包含任务发放和
收尾，不使用这里的五窗口 cohort。

Trial diagnostics 为每个窗口持久化 offered、started、completed、latency eligible/missing 和
cross-window completion 数量，使分母可追溯。

## 结果与可观测性

Session/Turn、Hook、日志和 SQLite 都不保存请求或响应正文。Runtime/transport 记录原始事实，
Metrics 定义公式和聚合语义。每次 Run 运行期由 SQLite 可靠提交正式事实；全部收尾与 writer 关闭后，由同源 Parquet 保存永久汇总和七天明细。SQLite 继续承担七天请求下钻，版本与明细期限固定，不双写测量热路径；`artifact_meta` 同时保存
artifact schema version 24 与 `standard-window-v15` measurement contract。SQLite 独立保存 typed
Trial facts（load profile、resource limits、comparison/repetition 和 scheduling fact），并增加
`quality_samples`，按 `request_id` 连接导入的样本分数与 perf Turn。Saver 或
ResultReader 打开旧 artifact 时立即失败，
不执行 migration，也不混读旧字段。

这一结果约束不限制独立离线命令的数据集、画像和 manifest 输出，也不将 HF cache 或临时
BlobStore 计为 Run 结果。报告与 Web/TUI 的结果展示从 ResultReader 派生，复用已有指标语义。

```text
Attempt / Turn / Session 终态事实
  -> Metrics queue (8,192 records)
  -> Metrics owner thread：Backend Python 公式 + DuckDB 聚合输入 -> MetricUpdate
  -> 公共层校验 Update 身份、保全事实并组装 ComputedResultBatch
  -> AsyncBatchWriter 异步消费循环：publish_results(ComputedResultBatch)
  -> Saver queue (8,192 records)
  -> SQLite owner thread：允许类型与正文/凭据/非有限数校验、orjson、事务提交

Trial finalize：排空事实和结果发布 -> 窗口聚合 -> 保存 TrialFact/汇总 -> flush SQLite
Run finalize：comparison 聚合 -> SaverRuntime.finalize -> ResultReader -> Exporter
```

没有第三条结果队列或核心 Hook 总线。每批最多 100 条输入，从首条开始最多等待 100 ms 组批；
队列容量按记录而非批次数计数。SQLite 每批提交；`flush()` 等待排队、处理和结果转交完成，
Saver 的 flush 还确认事务提交。大于队列容量的最终汇总在测量区间外分块写入并 flush。
SQLite 使用原位 UPSERT 更新结果，不用 `INSERT OR REPLACE` 删除并重新插入父行，避免持续
落盘后 Session/Trial 终态更新对已有子记录反复做外键扫描。写入语句只在 owner thread 打开
固定 schema 时生成一次；无 ORM、动态 schema 或 migration。
Turn 结果在请求结束后的运行过程中可被独立连接读取；收尾不分页读取、反序列化或重建 Turn。
Engine 只写 Session 启动状态，Session 终态与指标由 Metrics 发布。

普通取消停止新到达，收敛 active/ready 工作后排空已接受事实，不写未 offered 的
Turn。Session/Attempt pending overflow 停止新到达、drain 已接纳工作后使 Trial 失败。
过载和 writer 故障使 Run 失败；已提交结果保留，不保证硬终止前尚未提交的数据可恢复。
HTTP 错误只保留状态码和安全诊断，不读取错误响应正文。

分布家族共用一次排名聚合查询，继续使用 `quantile_disc`、`stddev_samp` 和原有权重；
comparison 在 SQL 中成组读取样本，bootstrap 算法、种子和缺失重复实验语义不变。
`RepetitionPlan.expected` 通过 `TrialFact` 传给 Metrics/Saver，结果阶段不读取 Scheduler 配置。
`ResultReader.comparison_points(run_id)` 提供通用 comparison 视图，不提供 sweep 或
`max_concurrency` 专用查询。Exporter 根据 Reader 返回的 Trial、指标、comparison、统计量、单位和
窗口展示，不导入标准 Metrics 实现；未知指标必须走通用展示路径。

## 收敛验证

常规执行 `uv lock --check`、`uv run pytest`、ruff、compileall 与 `git diff --check`。
`PERF_BENCHMARK_PERFORMANCE_GUARDRAILS=1 uv run pytest tests/performance/test_client_saturation.py`
显式检查客户端饱和门槛，full 场景还必须在运行中观测到已提交 Turn。

`benchmarks/preparation.py` 用同一数据集和独立进程测量 loader open、读取、normalization、selector、
seal/decode、全量对象创建和总耗时。使用新 cache-dir 跑 miss，再复用该目录跑 hit；阶段时长互不重叠。
峰值 RSS 是主进程的 `ru_maxrss`，不包括 Hugging Face cache 构建子进程。
核心按领域、测量、执行与资源不变量的公共职责统计，采用 11,000 物理行软限制，超出时只报告提示、不阻断 CI；
具体应用、Plugin/Hook、离线工具和外部集成单独报告，详见 [代码规模规则](code-size.md)。
性能门槛独立执行，不通过删除功能、校验、必要注释或移动公共 Host/support 规避规模报告。

## Plugin 与 Hook 扩展契约

八个阶段分别使用面向各自变化轴的接口，不共享空父类。HTTP 适配器在 Python 实现
`HttpRequestPlugin.build_request`，在具体 Rust crate 实现 `Decoder`。
Python 公共 runtime 拥有正文准备与释放，Rust 公共 Host 拥有连接、HTTP、反压、读取时间戳和取消。
四个开环/闭环 Scheduler Plugin 共用公共 `pipeline.scheduling` 的 rate clock、pending queue、admission lease、
worker、retry 和 next-turn 机制。`trace-timeline` 复用同一 `SchedulerBase`；`trace-causal` 复用 Turn 策略，自行安排依赖图到达，不启用 retry 或 cycle。仅 run.before_start、trial.before_start
允许 inline Hook 修改 name、metadata；trial.before_start 还允许修改 request_parameters，
在 runtime 创建前保存到 Trial.parameters.request_parameters。其余事件只能后台观察不可变事实。
后台调用有 `hooks.timeout_seconds` 上限（默认 30 秒，绑定可覆盖）；超时记一次失败并继续，
避免永不返回的 Hook 挂住 `close()`。单个 worker 上 `close()` 的最坏等待约为 队列长度 × (`timeout_seconds` + 宽限期)。`close()` 逐个 drain 已退出的 worker，多个 worker 的等待会累加。
放弃后的 Hook 可能仍在后台运行，并与同一 Hook 实例的下一次事件重叠。
放弃的任务保留引用，不挡住事件循环关闭。
`lifecycle` 观察 `run.completed` 的冻结 snapshot 并写成 LifecycleNote，见 [examples/hooks/README.md](../examples/hooks/README.md)。
请求由 Executor Plugin 构造，协议负责应用 Trial 请求参数；并发、重试等调度参数仍由 Scheduler 管理。
详细签名、资源所有权、取消恢复和结果语义见 [Plugin runtime 契约](plugin-runtime.md)。

可选 ObservationRuntime 在八 Stage 之外管理一个观测子进程。请求 Trace 身份/概要时间随 Metrics →
Saver 保存；采样输出事件通过临时诊断消息直送 Observer/OTLP，不进入 SQLite；子进程通过 ResultReader 的提交游标分页派生 Prometheus 和 OTLP，Hook 仅做低频通知。
它不触发 flush、改变请求结果或重算指标。schema 24 / observation-v2 与 standard-window-v15 分别管理
诊断事实和测量公式，详见 [Observation](observation.md)。

Executor 使用 `executor.settings.cache_isolation: none | salt | first_turn_prefix`，默认 `none`。
五种协议均可选择 `salt`，通过顶层 `cache_salt` 请求后端按盐隔离，不改写输入文本。
Chat、Responses 和 Completions 还支持 `first_turn_prefix`：每次构建完整请求时，在首条有效
user 内容或 completions prompt 前幂等插入 `[rid:…]` marker；后续 snapshot、recorded/live 请求
仍保留相同前缀且不重复叠加。Embedding 和 Rerank 拒绝该文本 marker 模式。
普通回放按 Trial/cycle 划分作用域，独立服务准备与正式阶段分域；`agentx-replay` 按重放树
划分，同一树的所有分支及 t* warmup/profiling 共享，新的树重放和 Trial 使用新值。
原始 PayloadRef 不变，盐值及 marker 不进入持久化、日志或 Hook；事实只描述采用的机制。
marker 会增加实际输入文本，不宣称已经补偿 token 数；服务端 usage 保留实测口径。
两种机制的真实后端缓存效果均需验证。用户不能通过 `request_parameters`
手工指定 `cache_salt` 或缓存隔离配置。
