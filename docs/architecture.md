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
| executor | 构造协议请求并解释响应、usage、完成标记和 continuation | typed Attempt 交接、prepare/execute/release、session/runtime close；HTTP/Duplex 传输、反压、收包打点与 decoder worker |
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

BlobStore 是一次性 append-only 临时存储：

```text
append(bytes) -> PayloadRef(offset, length)
seal()         -> flush + read-only mmap
view(ref)      -> memoryview
close()        -> close mmap and temporary file
```

它没有异步 writer、response writer、temporary writer、per-session release、分块协议或 `fsync`。
文件数量不是外部契约；当前实现使用系统临时文件。请求和 recorded response 可以位于同一 blob。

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

Scheduler 配置 `max_concurrency=C` 时，ready window 容量为 C；最多同时存在 C 个
in-flight body 和 C 个 ready body，因此发送工作集约为 `2 × C × request body`。
无 Scheduler 并发上限时不创建隐式 semaphore，ready 容量为 `max_pending_requests`，实际
in-flight body 由 rate 和服务时间自然决定。没有更前置的正文预取层。

Executor 将 BlobStore 的 mmap slice 直接放入 `PreparedBody.segments`，由 HTTP socket 反压发送，
不会先拼成一个完整 Python `bytes`；openai-chat 的 Rust worker 另有一份当前请求正文缓冲。recorded continuation 从 BlobStore 读取；live continuation
只保存在当前 Session 执行的私有字典中，Session 成功、失败或取消后立即清空。

`Turn` 不保存 response body 或 response PayloadRef。`AttemptInput` 是 runtime 的冻结输入，
`PreparedAttempt` 是 preparation/release 交接对象，`AttemptResult` 返回独立请求事实以及可选的 live
continuation bytes；ExecutionEngine 收口 exactly-once release、session/runtime close 和 continuation，
Metrics 处理事实。snapshot/live 正文组装在后台 worker thread 中完成，
不会与正在收流的 event loop 竞争同步 JSON 工作。

## Typed Trial 与四类 Scheduler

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

Scheduler Plugin 只有四个显式实现：

| Plugin | 核心配置 | 语义 |
| --- | --- | --- |
| `single-turn-closed-loop` | `max_concurrency` 整数或列表 | Session 并发等于 Attempt 并发；列表与 `repetitions` 产生严格串行 Trial |
| `single-turn-open-loop` | `request_rate`、`max_pending_requests`、可选 `max_concurrency` | Session rate 等于 request rate，到达不等待请求完成 |
| `multi-turn-closed-loop` | `max_active_sessions`、`max_concurrency` | 同时维持 S 个 Session，全局最多 C 个 Attempt，同 Session Turn 严格串行 |
| `multi-turn-open-loop` | `session_rate`、`request_rate`、两个 pending 上限，两个并发上限可选 | Session 和 Request 使用独立时钟，后续 Turn 仍服从因果关系 |

默认不配置 `stop`。Selector 完成后，Trial 把实际选中的 Session 数 M 解析为
`stop: {session_count: M}` 并持久化 `stop_source: selector`；每个 plan 只调度一次，此时不配置、
也不持久化 `on_exhausted`。闭环在 Session 完成后立即补位，开环按 Session rate 产生这 M 个到达；
Comparison/repetition 的每个 Trial 都重放这份选择结果一次。

显式配置时，`stop` 必须且只能选择 `session_count` 或 `duration_s`，并同时显式配置
`on_exhausted: cycle|error`；单独配置 `on_exhausted` 立即拒绝。duration 到期后不再产生新
Session、Turn 或 retry；已 offered Attempt 继续准备、准入和完成，未完整对话的 Session 以
`cancelled/duration_elapsed` 结束。
已执行 Attempt 事实不回退，未执行 Turn 保持 pending 且不持久化。

Open-loop 的 constant/Poisson 都使用单调时钟的绝对累计目标点，第一个到达位于
`t0`。没有 eligible Turn 或客户端已落后时从当前时间重新整形，不积攒信用、不突发追赶。
已 offered 但被并发上限挡住的 Attempt 保留 ticket 和排队时间；retry 是新 Attempt，
重新经过 request rate、prepare 和 concurrency admission。
`actual_session_rate` 与 `actual_request_rate` 使用观测到的首末到达间隔
`(n - 1) / (last - first)`，不把响应 drain 混入到达率；少于两个到达点时标记 unavailable。
完成吞吐仍由 `workload_rps` 表达。

## 请求接收与解析

`openai-chat` 每个 Trial 使用独立 Rust 执行进程。Python 保留请求构造、Scheduler、ExecutionEngine、
Metrics 与 Saver；Rust 公共 Host (`runtime/rustprocess`) 拥有 Reqwest 连接池、请求发送、原始 bytes
读取打点、SSE 分帧与传输取消；具体协议目录的 Rust decoder 拥有 JSON、usage、工具调用、完成标记和
continuation。没有 OpenAI Python 解码回退。其他 Python HTTP/Duplex 扩展仍使用公共 Python 模板。

Python 将 `PreparedBody.segments` 以 64 KiB 分段写入有反压的二进制 IPC，不拼接或 Base64 编码。
Rust 为当前 Attempt 接收一份正文缓冲，再由 Reqwest 发送。Scheduler 的 active/ready window 仍是唯一
请求数量边界；这会额外增加约 active C × request body 的 Rust 正文工作集。响应正文只在当前 Rust
Attempt 内解析；完成后仅传回请求事实、trace、usage 及确有后续 live Turn 时的 continuation。
独立控制 socket 发送取消，正文传输不会阻塞取消通知。父进程取消后仍等待响应结算与正在发送的正文
完成或进程失败，再释放 mmap view；worker 异常退出使 Run 失败，已提交 SQLite 结果保留。

Rust 在 Reqwest Body.Read 返回原始 bytes 后立即打点。macOS 使用 CLOCK_UPTIME_RAW，Linux 使用
CLOCK_MONOTONIC，与 CPython perf_counter_ns 共用纳秒时钟；启动时用三次往返区间验证，失败立即终止，
不使用近似 IPC 偏移投影。时间表示应用读取 bytes，不表示网卡或内核收包；Rust 的调度、缓冲和前序解析
仍可能推迟下一次读取。当前事件的 TTFT/ITL/TPOT/E2E 不包含随后发生的解析、IPC、Hook 或数据库处理。
按输出数和首输出后延迟的 AttemptPlan 在 Rust 内触发、决策和施加；外部取消保留 Python 决策时间及 Rust
实际施加时间。Engine 继续拥有 result_ready_ns 和最终领域状态。

Rust SSE reader 使用标准库 bufio.Scanner 提供有界缓存，支持 BOM、CR/LF/CRLF、多行 data 和分片，
只在空行处分发，EOF 丢弃未完成尾部；字段与注释累计上限为 1 MiB，不计行分隔符。
验证过的 go-sse v0.11 会在 EOF 补发事件且把分隔符计入额度，不能满足现有测量契约，因此没有采用。
OpenAI 只消费 data，不执行 SSE 自动重连；重试仍由 Scheduler 决定。

Python HTTP/Duplex 模板仍在 aiohttp 交出 bytes 时记录 ReceivedChunk，并使用 Trial 私有
StreamDecoderPool 在后台解析。其 8,192 chunk 上限、过载失败及资源清理契约不变；它不参与
openai-chat 的收流路径。openai-chat 已删除 decoder_workers 配置，未知配置启动时拒绝。
协议错误只返回安全类型，不输出原始 data、JSON 摘录或上游 error 对象。

每次 Attempt 的 `ResponseTrace` 与不可变标量快照一起提交 Metrics。Turn 终态复用最终 Attempt
的事实；请求公式只有一份实现，之前失败的 Attempt 不混入最终 Turn 的延迟分布。Metrics owner thread 通过 Python 函数派生请求标量与 ITL，向 DuckDB 追加聚合输入，随后释放
原始 samples；只保留窗口、分布和 comparison 真正需要的列。event loop 不执行 JSON serialization、
指标公式或数据库语句。`request.started`、首输出与 usage Hook
在网络测量结束后按原始 `at_ns` 分发。逐 chunk Hook 已删除。
输出样本为不可变的 `(event_index, received_ns, output_chars)` 整数 tuple；不使用每条都要被 GC
跟踪的 tuple 子类。生产代码不关闭 GC、不修改 GC 阈值，接收打点位置保持不变。

聚合使用 DuckDB 内存连接与临时表，通过 `memory_limit` 和 `temp_directory` 管理可溢写状态；
该限制不是进程 RSS 硬上限，复杂聚合仍可能因内存不足失败。
不为可丢弃的中间数据支付持久化 WAL 提交成本。SQLite 的事务提交和耐久性设置不变。
这一选择复用 [DuckDB 临时表与溢写能力](https://duckdb.org/docs/current/sql/statements/create_table#temporary-tables)，
不将所有聚合数据无上限留在 Python 内存中。

## 响应测量合同

`RequestMeasurements.response_mode` 明确区分 `stream` 与 `non_stream`。流式响应必须收到完整的
`data: [DONE]` SSE 事件，才能成功；在此之前 EOF，即使已有输出或 finish_reason，也判为失败并
保留完整事件产生的部分 trace 和 usage。收到 DONE 即关闭响应，不等 HTTP EOF，也不处理后续数据；
无有效输出仍判为失败。非流式继续以最后一个正文 raw chunk 作为完成时间。

事件时间取最早足以确定终止空行的 `ReceivedChunk.received_ns`：跨块事件使用完成块时间，
同块完成的多个事件共享时间，CR 到达即构成合法行结束，随后 LF 不重复结束。解析线程不得
重新打点。成功的流式 `response_completed_ns` 使用完整 DONE 事件时间，而不是 EOF 或解析完成时钟。
异常／取消保留既有的请求终止打点，结合失败／取消终态使用，不表示协议成功完成；失败请求仍使用真实终态参与统计。
这修正了旧实现按 data 单行提前发布及接受不完整尾部的行为，保留原有延迟公式与单位。

`output_event_count` 只统计非空 content、reasoning、tool/function name
或 arguments；role、空 delta、usage、finish、ping 和 `[DONE]` 不建立输出事件。

- `e2e = response_completed - request_start`，表示完整协议请求结束；
- `time_to_last_output`：流式使用最后输出事件，非流式使用完整 body 到达；
- `response_drain`：仅流式可用，为协议结束减最后输出；
- 非流式的 TTFT、TPOT、ITL、prefill/decode throughput 均 unavailable，reason 为
  `non_streaming_response`；
- TPOT 仅在流式、completion tokens 大于 1、至少两个输出事件且首尾时间严格递增时可用；
- ITL 遵循 vLLM benchmark 的公开习惯，表示相邻 output-event interval，不声称是真实 token 边界。
  source 固定为 `protocol_output_event`，diagnostics 固定写入
  `itl_contract=output_event_interval`；同一 raw chunk 内的多个事件允许产生 0 ms ITL。

公式版本为 `standard-window-v8`。公开 TTFT/E2E（含 Session 首轮/后续轮 TTFT）使用 s；
TPOT/ITL 及其他延迟使用 ms，token 吞吐使用 tok/s。原始时间戳仍为 ns，窗口与分母不变。
SLO 阈值支持带单位值，见 [sweep-slo.md](sweep-slo.md)。

## Window cohort

所有窗口均为半开区间 `[start, end)`，不再要求请求完整落在窗口内：

- offered 按 `offered_ns`；
- admitted、成功率、延迟和每请求分布按 request-start cohort，允许在窗口外完成；
- workload RPS、token totals 与 token throughput 按成功 response-completion cohort；
- Session duration/成功率按 session-start cohort，sessions completed/failed 按 completion cohort；
- concurrency 与 active sessions 继续按窗口积分。

Standard Metrics 的可选 `goodput.rules` 对 request-start cohort 中每个成功请求执行
TTFT/TPOT/E2E 联合 AND 判定。`goodput_qualified` 为合格数，`goodput_rate` 为合格数除以
窗口时长，`goodput_percentage` 为合格数除以该 cohort 的 admitted 数；失败、取消和必需
指标不可观测均不合格，但不从分母删除。

Trial diagnostics 为每个窗口持久化 offered、started、completed、latency eligible/missing 和
cross-window completion 数量，使分母可追溯。

## 结果与可观测性

Session/Turn、Hook、日志和 SQLite 都不保存请求或响应正文。Runtime/transport 记录原始事实，
Metrics 定义公式和聚合语义。每次 Run 的 SQLite 数据库是唯一权威持久化结果；`artifact_meta` 同时保存
artifact schema version 14 与 `standard-window-v8` measurement contract。schema 14 独立保存 typed
Trial facts（load profile、resource limits、comparison/repetition 和 scheduling fact）。Saver 或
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
核心按领域、测量、执行与资源不变量的公共职责统计，8,500 物理行预警、10,000 行 CI 硬门槛；
具体应用、Plugin/Hook、离线工具和外部集成单独报告，详见 [代码规模规则](code-size.md)。
性能门槛与代码量门槛互不替代，不通过删除功能、校验、必要注释或移动公共 Host/support 达标。

## Plugin 与 Hook 扩展契约

八个阶段分别使用面向各自变化轴的接口，不共享空父类。Python HTTP 适配器实现
`build_request/create_decoder`；Rust HTTP 适配器在 Python 构造请求，在具体 Rust package 实现 Decoder。
Duplex 适配器定义初始化、双向输入、事件关联、取消与上下文调整。
HTTP/Duplex 公共 runtime 拥有连接、POST、反压、原始 bytes 接收时间戳、decoder worker 和资源释放。
四个 Scheduler Plugin 共用公共 `pipeline.scheduling` 的 rate clock、pending queue、admission lease、
worker、retry 和 next-turn 机制。仅 run.before_start、trial.before_start
允许 inline Hook 修改 name、metadata；trial.before_start 还允许修改 request_parameters，
在 runtime 创建前保存到 Trial.parameters.request_parameters。其余事件只能后台观察不可变事实。
请求由 Executor Plugin 构造，协议负责应用 Trial 请求参数；并发、重试等调度参数仍由 Scheduler 管理。
详细签名、资源所有权、取消恢复和结果语义见 [Plugin runtime 契约](plugin-runtime.md)。

可选 ObservationRuntime 在八 Stage 之外管理一个观测子进程。请求 Trace 身份/诊断时间随 Metrics →
Saver 保存；子进程通过 ResultReader 的提交游标分页派生 Prometheus 和 OTLP，Hook 仅做低频通知。
它不触发 flush、改变请求结果或重算指标。schema 14 / observation-v1 与 standard-window-v8 分别管理
诊断事实和测量公式，详见 [Observation](observation.md)。

`openai-chat` 默认启用 `executor.settings.cache_salt_on_cycle: true`。当 Scheduler 为
Session 记录 `metadata.cycle >= 1` 时，Executor 会在请求顶层加入工具生成的
`cache_salt`；同一 Session 的 Turn 和 retry 共用一个 salt，不同重放 Session 不同。
salt 不改写 messages、PayloadRef 或 token 计数，也不进入持久化、日志或 Hook；
Turn metadata 只记录 `cache_salt_applied=true`。不支持该 vLLM 扩展的服务必须显式设为
`false`。用户通过 `request_defaults` 或 `request_parameters` 手写 `cache_salt` 会立即被拒绝。
