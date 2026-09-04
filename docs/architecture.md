# 八阶段 LLM 基准内核

## 固定数据流

```text
loader -> normalization -> selector -> PreparedCorpus
                                      -> scheduler -> executor
                                                   -> metrics -> saver -> exporter
```

八个 Stage Plugin 都必须显式配置。它们的职责是：

| Stage | 责任 |
| --- | --- |
| loader | 按 `batch_rows` 读取 raw Arrow batch，并追加稳定的 `source_order` |
| normalization | 定义 Session 与 Turn 顺序语义，将正文追加到 BlobStore，输出 normalized metadata |
| selector | 在线程中直接查询 Arrow metadata，完成排序、过滤、limit 和最终 ordinal |
| executor | 构造目标协议请求，解释响应语义与完成标记，调用 transport 并记录事实 |
| scheduler | Session/Attempt 到达、准入、速率、并发、retry、停止与有界 ready window |
| metrics | Backend 的批内公式、窗口和 sweep 聚合、DuckDB memory/temp 设置；公共层接收事实并发布完整结果 |
| saver | 后台序列化和逐批提交每次 Run 的唯一权威 SQLite 结果 |
| exporter | 在线程中只通过 `ResultReader` 读取并渲染结果 |

## Plugin 注册与配置选择

Plugin 使用 `@register_plugin(stage=..., name=..., description=...)` 在实现旁直接登记。
装饰器创建不可变 `PluginSpec`，返回原类或无参工厂；不包装执行方法、不创建运行实例，
也不将名称等元数据重复附加到 Plugin 类或实例。

`plugins.create_registry()` 内的显式导入触发登记，再浅拷贝默认目录供 Coordinator 使用。
每个副本独立持有 `(stage, name)` 字典并共享不可变定义；修改或替换一个副本不影响其他
副本或默认目录。导入列表定义可用实现，`pipeline.<stage>.plugin/settings` 决定本次运行
选择哪个实现及其配置。未选中的实现仍被导入，但不会创建 Stage 运行实例。

`StageRegistry.register()` 是同一个装饰器接口，重复键默认报错；测试在独立 Registry 上
显式使用 `replace=True` 替换实现。默认目录在启动导入阶段登记，运行期间不修改；不提供
自动发现、类路径配置、别名、热重载或导入失败 fallback。Hook 注册机制独立于此接口。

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
Trial 持有 runtime、collector 和 SessionStream；Run 持有 MetricsRuntime、Saver、Hook dispatcher
与 PreparedCorpus。StageContext 只包含本 Stage settings、基础标识、事件、取消和正文访问，
不暴露完整 config。TrialContext 直接持有本 Trial 的 recorder，不通过 RunContext 转发。

## 执行内存与多轮历史

Scheduler 配置 `max_concurrency=C` 时，ready window 容量为 C；最多同时存在 C 个
in-flight body 和 C 个 ready body，因此发送工作集约为 `2 × C × request body`。
无 Scheduler 并发上限时不创建隐式 semaphore，ready 容量为 `max_pending_requests`，实际
in-flight body 由 rate 和服务时间自然决定。没有更前置的正文预取层。

Executor 将 BlobStore 的 mmap slice 直接放入 `PreparedBody.segments`，由 HTTP socket 反压发送，
不会先拼成一个完整 Python `bytes`。recorded continuation 从 BlobStore 读取；live continuation
只保存在当前 Session 执行的私有字典中，Session 成功、失败或取消后立即清空。

`Turn` 不保存 response body 或 response PayloadRef。`AttemptResult` 返回独立请求事实以及可选的 live
continuation bytes；Metrics 处理事实，Engine 管理 continuation。snapshot/live 正文组装在后台 worker thread 中完成，
不会与正在收流的 event loop 竞争同步 JSON 工作。

## 四类 Scheduler 与停止语义

Scheduler Plugin 只有四个显式实现：

| Plugin | 核心配置 | 语义 |
| --- | --- | --- |
| `single-turn-closed-loop` | `max_concurrency` 整数或列表 | Session 并发等于 Attempt 并发；列表与 `repetitions` 产生严格串行 Trial |
| `single-turn-open-loop` | `request_rate`、`max_pending_requests`、可选 `max_concurrency` | Session rate 等于 request rate，到达不等待请求完成 |
| `multi-turn-closed-loop` | `max_active_sessions`、`max_concurrency` | 同时维持 S 个 Session，全局最多 C 个 Attempt，同 Session Turn 严格串行 |
| `multi-turn-open-loop` | `session_rate`、`request_rate`、两个 pending 上限，两个并发上限可选 | Session 和 Request 使用独立时钟，后续 Turn 仍服从因果关系 |

每个 Scheduler 必须且只能选择 `stop.session_count` 或 `stop.duration_s`，并显式配置
`on_exhausted: cycle|error`。duration 到期后不再产生新 Session、Turn 或 retry；已 offered
Attempt 继续准备、准入和完成，未完整对话的 Session 以 `cancelled/duration_elapsed` 结束。
已执行 Attempt 事实不回退，未执行 Turn 保持 pending 且不持久化。

Open-loop 的 constant/Poisson 都使用单调时钟的绝对累计目标点，第一个到达位于
`t0`。没有 eligible Turn 或客户端已落后时从当前时间重新整形，不积攒信用、不突发追赶。
已 offered 但被并发上限挡住的 Attempt 保留 ticket 和排队时间；retry 是新 Attempt，
重新经过 request rate、prepare 和 concurrency admission。
`actual_session_rate` 与 `actual_request_rate` 使用观测到的首末到达间隔
`(n - 1) / (last - first)`，不把响应 drain 混入到达率；少于两个到达点时标记 unavailable。
完成吞吐仍由 `workload_rps` 表达。

可交互状态调度图以 JSON specification 为源，HTML 为总览，SVG 可用于静态文档：

- Queue Topology / Dataflow：[HTML](diagrams/scheduler-queue-topology.html) · [SVG](diagrams/scheduler-queue-topology.svg) · [JSON](diagrams/scheduler-queue-topology.json)
- Session–Turn–Attempt Lifecycle：[HTML](diagrams/scheduler-lifecycle.html) · [SVG](diagrams/scheduler-lifecycle.svg) · [JSON](diagrams/scheduler-session-turn-attempt.json)
- Closed-loop Workflow：[HTML](diagrams/scheduler-closed-loop.html) · [SVG](diagrams/scheduler-closed-loop.svg) · [JSON](diagrams/scheduler-closed-loop.json)
- Open-loop Dual-rate Workflow：[HTML](diagrams/scheduler-open-loop.html) · [SVG](diagrams/scheduler-open-loop.svg) · [JSON](diagrams/scheduler-open-loop.json)
- Stop / Exhaustion / Overload Workflow：[HTML](diagrams/scheduler-stop-exhaustion.html) · [SVG](diagrams/scheduler-stop-exhaustion.svg) · [JSON](diagrams/scheduler-stop-exhaustion.json)

## 请求接收与后台解析

`HttpResponse.chunks()` 在 aiohttp 交出每段原始 bytes 后立即创建
`ReceivedChunk(data, received_ns)`。时间戳使用 `perf_counter_ns()`，早于 SSE framing、JSON、Hook、
Metrics 和数据库操作。

这里记录的是应用读取到 bytes 的时间，不是网卡或内核收包时间；底层缓冲、event-loop 调度及
此前的 GIL 竞争仍可能推迟读取。HTTP POST、连接池、分段发送及 socket 反压属于底座 transport；
URL、鉴权、请求字段、响应语义和协议完成判定属于 Executor Plugin。

底座 `runtime.sse.SSEDecoder` 是同步、无 I/O 的标准 SSE 解帧 module；它只接受
`ReceivedChunk`，逐个产出不可变 `SSEEvent(event, data, id, retry, received_ns)`。调用者按顺序
消费 `feed()` 返回的迭代器；若提前停止消费，必须调用 `finish()` 并丢弃迭代器，不可再 feed。
它支持 UTF-8/BOM、LF/CRLF/CR、注释、多行 data、标准字段及跨块分片；不识别 JSON、OpenAI
字段或 `[DONE]`。id 与最后有效的 retry 只维护和透传，不触发自动重连或重试。
每个未完成事件的字段／注释行累计最多 1 MiB 原始字节（不计行分隔符，包含未完成行），
超过即失败；空行结束事件后重置额度。`finish()` 释放缓存并丢弃未完成尾部，不补造事件。
实现以 [WHATWG SSE 解帧规则](https://html.spec.whatwg.org/multipage/server-sent-events.html#event-stream-interpretation)
为准，复用标准库，不新增 HTTP 栈或依赖库的私有 decoder。

每个 Trial 的公共 HTTP/Duplex runtime 创建私有 `StreamDecoderPool`：线程数为
`decoder_workers` 显式配置值，未配置时为可用 CPU 数；它与 Scheduler 并发上限解耦。请求按
round-robin 固定到一个 shard，同一请求严格有序。event loop
只读取 `ReceivedChunk` 并执行有界 `put_nowait`；总 pending chunk 上限固定为 8,192。后台线程增量完成
SSE/JSON 解析、usage、continuation 和 output-event sample 构造。队列满时立即取消 Run 并将测量判为
invalid，不等待也不丢核心 Measurement。
过载错误在解码池中保留，停止 admission、排空已接收事实并释放资源后由 close 再次上报；
因此 Trial／Run 保持 failed，不会被用于停止执行的取消信号覆盖成 cancelled。用户主动取消不受影响。

SSE framing 与 OpenAI JSON 解析仍在同一后台 worker 中连续执行，不新增队列或线程池。
插件 `openai_chat.response` 保留 usage、工具调用、continuation 和输出判定，不将其上移至底座。
协议错误只暴露错误类型和安全的行列位置，不输出原始 data、JSON 摘录或上游 error 对象。

每次 Attempt 的 `ResponseTrace` 与不可变标量快照一起提交 Metrics。Turn 终态复用最终 Attempt
的事实；请求公式只有一份实现，之前失败的 Attempt 不混入最终 Turn 的延迟分布。Metrics owner thread 通过 Python 函数派生请求标量与 ITL，向 DuckDB 追加聚合输入，随后释放
原始 samples；只保留窗口、分布和 sweep 真正需要的列。event loop 不执行 JSON serialization、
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

公式版本为 `standard-window-v4`。

## Window cohort

所有窗口均为半开区间 `[start, end)`，不再要求请求完整落在窗口内：

- offered 按 `offered_ns`；
- admitted、成功率、延迟和每请求分布按 request-start cohort，允许在窗口外完成；
- workload RPS、token totals 与 token throughput 按成功 response-completion cohort；
- Session duration/成功率按 session-start cohort，sessions completed/failed 按 completion cohort；
- concurrency 与 active sessions 继续按窗口积分。

Trial diagnostics 为每个窗口持久化 offered、started、completed、latency eligible/missing 和
cross-window completion 数量，使分母可追溯。

## 结果与可观测性

Session/Turn、Hook、日志和 SQLite 都不保存请求或响应正文。Runtime/transport 记录原始事实，
Metrics 定义公式和聚合语义。每次 Run 的 SQLite 数据库是唯一权威持久化结果；`artifact_meta` 同时保存
artifact schema version 5 与 `standard-window-v4` measurement contract。Saver 或 ResultReader 打开旧 artifact 时立即失败，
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

Trial finalize：排空事实和结果发布 -> 窗口聚合 -> 保存汇总 -> flush SQLite
Run finalize：sweep 聚合 -> Saver.finalize -> ResultReader -> Exporter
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
sweep 在 SQL 中成组读取样本，bootstrap 算法、种子和缺失重复实验语义不变。
`single-turn-closed-loop` 通过 Trial 参数传递 `expected_repetitions`，Metrics/Saver 不读取 Scheduler 配置。
Exporter 根据 ResultReader 返回的指标集合、统计量、单位和窗口展示，不导入标准 Metrics 实现。

## 收敛验证

常规执行 `uv lock --check`、`uv run pytest`、ruff、compileall 与 `git diff --check`。
`PERF_BENCHMARK_PERFORMANCE_GUARDRAILS=1 uv run pytest tests/performance/test_client_saturation.py`
显式检查客户端饱和门槛，full 场景还必须在运行中观测到已提交 Turn。

`benchmarks/preparation.py` 用同一数据集和独立进程测量 loader open、读取、normalization、selector、
seal/decode、全量对象创建和总耗时。使用新 cache-dir 跑 miss，再复用该目录跑 hit；阶段时长互不重叠。
峰值 RSS 是主进程的 `ru_maxrss`，不包括 Hugging Face cache 构建子进程。性能门槛与核心 6,000 物理行硬门槛
互不替代，不通过删除功能、校验、必要注释或将 Python 搬成 SQL 达标。

## Plugin 与 Hook 扩展契约

八个阶段分别使用 ABC，不共享空父类。HTTP 适配器只实现 build_request/create_decoder；
Duplex 适配器定义初始化、双向输入、事件关联、取消与上下文调整。四个 Scheduler Plugin 共用私有
rate clock、pending queue、admission lease、retry 和 next-turn 机制。仅 run.before_start、trial.before_start
允许 inline Hook 修改 name、metadata；trial.before_start 还允许修改 request_parameters，
在 runtime 创建前保存到 Trial.parameters.request_parameters。其余事件只能后台观察不可变事实。
请求由 Executor Plugin 构造，协议负责应用 Trial 请求参数；并发、重试等调度参数仍由 Scheduler 管理。
完整签名、场景配置、结果语义和验收依据见 [公共执行模板](plugin-runtime.md)。
