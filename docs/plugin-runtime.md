# Plugin、Hook 与公共执行模板

Plugin 提供阶段能力与策略；Hook 在 Run / Trial 开始前修改 name、metadata，Trial 开始前还可覆盖请求参数；其余事件后台观察不可变事实。
底座执行操作并维护状态和资源。
阶段接口位于 `pipeline/contracts/stages.py`，指标、持久化和读取结果接口位于
`pipeline/contracts/results.py`；显式注册、`settings_schema` 和 `create_registry()` 导入规则不变。

## 八个阶段

| Stage ABC | 必须实现 | 可复用模板 |
| --- | --- | --- |
| LoaderPlugin | open(run, ctx) | DatasetSource 批读取与资源管理 |
| NormalizationPlugin | transform(source, run, ctx) | AdapterNormalization：只实现 normalize_record |
| SelectorPlugin | select(source, run, ctx) | MetadataSelector：只实现 select_metadata |
| ExecutorPlugin | create_runtime(trial, ctx) | HttpExecutorPlugin、DuplexExecutorPlugin |
| SchedulerPlugin | schedule(trials, ctx) | 四类 Scheduler 共用的私有 rate/queue/lease 机制 |
| MetricsPlugin | create_backend(settings) | MetricsRuntime 接收事实、组批和发布；Backend 计算指标与聚合 |
| SaverPlugin | open(run, ctx) | AsyncBatchWriter；持久化和 ResultReader 由插件实现 |
| ExporterPlugin | export(run_id, reader, ctx) | 仅依赖 ResultReader |

基类的必需方法使用 `abstractmethod`。默认模板的策略方法可以只覆盖所需部分。
没有统一空 StagePlugin、Factory 中转、自动发现或旧接口兼容路径。

## Metrics 计算接口

`MetricsPlugin.create_backend(settings)` 返回一个计算 Backend。Coordinator 使用公共
`pipeline.metrics.MetricsRuntime` 连接 Backend 与 Saver；Backend 不持有发布回调或可变领域对象。

Backend 的 `open()`、`consume(facts)`、`finalize_trial(trial_id, status, parameters)`、
`release_trial(trial_id)`、`finalize_run(run_id)`、`close()` 都在同一个 owner thread 调用。
`consume` 接收冻结的 TurnFact、AttemptFact、SessionFact、OccupancyFact，返回 MetricUpdate 序列。
Update 的 scope 为 turn/session/attempt；Turn、Session 按 ID，Attempt 按 `(turn_id, attempt)` 匹配。
每条终态事实必须返回一个指标字典，允许为空；occupancy 不返回 Update。缺失、重复、未知身份立即失败。

公共层在记录时隔离 metadata、usage、时间和场景事实，并复用不可变 response samples。
Engine 直接调用 `record_turn(turn, trace)` 交付最终 Attempt 的样本，`record_attempt(turn, result)`
从对应 AttemptResult 取值；样本的 Turn/Attempt 身份不符立即拒绝。
公共层将计算结果附加到事实，发布 ComputedResultBatch；Plugin 只返回指标，不能改写事实字段。

Trial 汇总返回 TrialMetricReport：points、windows、counts、diagnostics；公共层等待已提交批次
转交完成，再写入 Trial measurements、发送 metrics.calculated，关闭 collector 时释放该 Trial 的计算状态。
消费或发布失败仍尝试释放状态与关闭 Backend，不把失败降级为空结果。

`standard` 的 Python 纯函数在线程中计算单请求指标与 ITL，DuckDB 保留聚合所需列和逐 ITL 样本，
负责窗口、精确分位数和加权统计。所有公式、目录及 DuckDB schema 属于该 Plugin。

## HTTP 适配器

继承 `runtime.http_executor.HttpExecutorPlugin`，实现：

```python
def build_request(self, turn, history, options, ctx) -> HttpRequestSpec: ...
def create_decoder(self, request) -> ResponseDecoder: ...
```

`options` 包含本 Executor 的 settings、当前 Session 和 attempt 编号。`history` 只包含本 Session
允许保留的 continuation。`HttpRequestSpec` 保存 URL、headers、小型 parameters、method、响应
mode（json/sse/binary）和 streaming 标记。`build_body(spec)` 在 build_request 完成后在线程中调用，
可以返回 PreparedBody、aiohttp JsonPayload、FormData 或 bytes。FormData 必须每次打开新的文件。
parameters 是请求 body 中的小型字段；messages、音频等正文内容不能放入其中。
Chat 继续将 mmap view 放入 PreparedBody.segments，避免重新复制完整请求。

Chat 的 settings 配置 model、stream、headers，request_defaults 配置 temperature、max_tokens、
ignore_eos、thinking、stream_options 等小型参数。Chat 在 create_runtime 中复制 settings，并应用
Trial.parameters.request_parameters：model、stream 覆盖对应 settings，其他字段覆盖 request_defaults。
Turn 提供的 requested_output_tokens 优先于这些默认 max_tokens，包括 Trial 提供的默认值。
Chat 根据最终 stream 选择 JSON/SSE decoder 与计时模式；stream=False 会移除 stream_options。
流式请求的 include_usage 默认 True，但尊重 request_defaults 显式设置的 False。
ignore_eos、thinking 等扩展字段按原结构透传，服务端支持哪些名称与取值由具体协议决定。
已声明 fixed/natural 的数据集仍校验输出长度与 EOS 约定，最终请求参数必须满足该测试语义。

Decoder 在有界解码 worker 中运行：

- `feed(frame)` 解释协议，返回 OutputProgress 或 None。`output_chars=None` 表示没有业务输出；
  `output_chars=0` 可表示有效音频输出。`terminal=True` 表示协议已经结束。
- `finish(termination)` 返回 DecodedContent：usage、输出字符数、输出类型、结束原因、continuation 和其有效性。
  每次 Attempt 只调用一次 finish；结束条件不满足时通过 DecodedContent.error 返回 ProtocolError，保留已有事实。
  feed 也可抛 ProtocolError 表示真实协议故障；其他异常视为插件代码故障，场景预期不能掩盖它。
- JSON 响应完整接收后才 feed；embedding/rerank 不必实现流式解析。
- SSEDecoder 负责通用 framing；ChatDecoder 负责 JSON、DONE、usage、reasoning 和 tool calls。
- `audio_ms` 描述本次输出的可播放时长。request.playback 计算连续模拟播放位置，并扣除音频缓冲耗尽后的空档；
  截断时仅可保留已消费且协议有效的内容，不能将全部收到的音频视为已播放。

HttpExecutorRuntime 拥有异步准备任务、aiohttp 传输、超时、最早可观测接收时间戳、
有界解码池、取消与资源释放。每次 Attempt 都有新的 decoder 和发送资源。Runtime 返回 AttemptResult，
不修改 Turn.measurements。每次 Attempt 通过 Executor Plugin 重新构造请求；准备在 ready 容量反压之内完成，
准备好的 POST body 继续占用 ready 名额，直到获得 concurrency lease。

## Duplex 适配器

继承 DuplexExecutorPlugin，仅实现 `create_adapter(session, settings)`。每个 Session 的 DuplexAdapter
实现 build_request、inputs、decode_event、create_decoder、cancel；initialize 默认无消息。

build_request 返回 DuplexRequestSpec。runtime 设置 `(turn_id, attempt)` key。inputs 返回 text/bytes
消息的异步生成器（async def + yield，底座负责 aclose）；decode_event 在解码 worker 返回 `(key, protocol_frame)`，底座先过滤其他 Attempt
的事件，再调用当前 decoder。cancel 编码取消生成及上下文截断消息，协议 decoder 必须识别最终确认。

收发并行，连接按 Session 持有。取消先停止输入，再发送取消/截断消息，等待同 Attempt 的终止确认。
`cancel_timeout_seconds` 默认 2 秒；未收到确认、主动断开或传输失败时标记不可恢复，拒绝后续发送。
取消当前生成与 close_session 分离。持久连接的 URL/headers 不能在后续 Attempt 修改；请求参数由
Adapter 的 build_request 逐次构造。测试适配器验证了发送尚未结束时接收、取消、迟到事件过滤及播放位置截断。

## Scheduler 和 TurnControl

公开 Scheduler 只有 `single-turn-closed-loop`、`single-turn-open-loop`、
`multi-turn-closed-loop` 和 `multi-turn-open-loop`。它们各自校验数据形态与配置，共用的
rate clock、Session/Attempt pending queue、admission lease、retry 和 next-turn 实现保持为插件私有代码。

| Plugin | 必需配置 | 可选上限 |
| --- | --- | --- |
| `single-turn-closed-loop` | `max_concurrency`、`stop`、`on_exhausted` | `max_concurrency` 可为整数列表，`repetitions` 产生串行 Trial |
| `single-turn-open-loop` | `request_rate`、`max_pending_requests`、`stop`、`on_exhausted` | `max_concurrency` |
| `multi-turn-closed-loop` | `max_active_sessions >= max_concurrency > 0`、`stop`、`on_exhausted` | 无 |
| `multi-turn-open-loop` | `session_rate`、`request_rate`、`max_pending_sessions`、`max_pending_requests`、`stop`、`on_exhausted` | `max_active_sessions`、`max_concurrency` |

`stop` 必须且只能包含 `session_count` 或 `duration_s`。`on_exhausted=cycle` 重用不可变
plan/PayloadRef 并生成新领域 ID；`error` 在可预判时于 Trial 开始前失败，运行中耗尽则
停止新到达、drain 后失败。Open-loop 还可配置 `arrival_distribution: constant|poisson`
和 `seed`；多轮从 seed 派生两条独立随机流。

有 `max_concurrency=C` 时，ready 容量为 C，工作集上限约为 C active body + C ready body。
无该上限时不创建 semaphore、不限制 aiohttp connector，ready 容量为 `max_pending_requests`。
Decoder worker 数由 Executor `decoder_workers` 独立配置，默认为 CPU 数。

Constant/Poisson rate clock 使用单调时钟的绝对累计 target，第一个到达在 t0。无 eligible
Turn 或客户端落后时重定基到 now，不突发追赶；已 offered 但被并发限制的 ticket 不丢弃。
时间事实为 `target_ns -> offered_ns -> admitted_ns -> request_started_ns -> first_output_ns ->
response_completed_ns`。request rate 以真实 Attempt 计算，包含 retry。
实际 Session/Request 到达率按首末到达点的 `(n - 1) / (last - first)` 计算，响应 drain 不进入
到达率；少于两个到达点时 unavailable，完成吞吐由 `workload_rps` 表示。

五张图均提供可维护 JSON、交互 HTML 和静态 SVG。总图为 Queue Topology
（[HTML](diagrams/scheduler-queue-topology.html) · [SVG](diagrams/scheduler-queue-topology.svg) ·
[JSON](diagrams/scheduler-queue-topology.json)）；分图为
[lifecycle](diagrams/scheduler-lifecycle.html)、[closed-loop](diagrams/scheduler-closed-loop.html)、
[open-loop](diagrams/scheduler-open-loop.html) 与 [stop/exhaustion](diagrams/scheduler-stop-exhaustion.html)，
各分图同目录下有同名 SVG 和 JSON 源文件（lifecycle 的源文件为
`scheduler-session-turn-attempt.json`）。

`run_turn(turn, control, ctx)` 必须等待并返回实际 control 结果。control 的基本操作：

- `await send()`：当前 Turn 的第一次 Attempt；重复发送或重开终态 Turn 会失败。
- `await retry(delay)`：只允许在失败 Attempt 完成、runtime 可恢复且 Turn 尚未结束时执行。
- `cancel(reason)`：取消当前等待或执行；默认不重试，并停止 Session。全局取消停止后续准入。

默认 retry.max_attempts=1（含首次），启用重试后 retry.delay_s 默认 0.2 秒。默认重试连接错误、超时、
临时断流和 HTTP 429/502/503/504，包括已有部分输出的失败。重试期间保留 Session 名额，in_flight 为 0。
失败输出不进入重试上下文。retry 创建新 Attempt，重新经过 request rate、prepare 和
concurrency admission；duration 到期时不创建新 retry，旧 Attempt 保持其失败事实。
Executor Plugin 的 build_request 可读取 options["attempt"]，按 Turn / Attempt 构造不同请求；
Scheduler 只决定是否以及何时重试。请求构造异常使工具执行失败，不伪造尚未准入的 Attempt。

plan_attempt 返回 AttemptPlan。首版触发条件为 after_outputs 或 after_first_output_ms（二选一），
动作 action 为 cancel 或 fail（客户端主动断开）。解码 worker 判断输出计数，单个计时器判断首输出后的
时间条件，不依赖后台 Hook。网络分片、usage-only、role 和空 delta 不算有效业务输出，更不视作 token。
触发后仍保留实际执行取消前已经到达的输出事实。Attempt 保存 plan、trigger_ns、decision_ns、applied_ns。

next_turn 返回 NextTurn(proceed, retain_partial, cancel_reason)。默认只在成功后继续；continue_on_cancel 可启用取消后继续，
retain_partial 控制 live continuation。无效的未完成工具调用不能保留；snapshot/recorded 仍使用录制输入。
未执行 Turn 保持 pending，不写成失败请求。

## Hook 权限

| Event | 模式 | 可修改字段 |
| --- | --- | --- |
| run.before_start | inline | name、metadata |
| trial.before_start | inline | name、metadata、request_parameters；不含调度 parameters |
| 其余事件 | background | 无；观察不可变 snapshot |

权限由固定事件白名单决定。省略 mode 时按事件选择上述模式；显式配置错误模式或未知事件在启动时立即失败。
调用统一使用 `await events.emit(name, payload, ...)`。两个 inline 事件要求 mapping 输入与处理结果，
返回结果经过字段白名单校验后合并回原始输入，未返回的字段保留原值；没有订阅者时也执行该校验。
Hook 返回 None 时继续使用当前输入。name 的非空字符串校验与 metadata 的 JSON 值校验由 Run / Trial 调用方负责。
Trial 的 request_parameters 输入是该 Trial 已有的请求覆盖值，默认空对象；返回值在 runtime 创建前
校验、复制并存入 Trial.parameters.request_parameters。只接受最多 64 KiB 的 JSON 对象；正文与连接、
鉴权字段不能放入其中。参数随 Trial 写入 SQLite，不放在 metadata 中传递控制指令。
并发、速率、重试与场景判定参数不向 Hook 开放。
两个 inline interceptor 按订阅顺序执行，完成后才继续；异常中止执行。Session、Turn、Request 路径
只发出 session.started、turn.started、request.queued、request.started 等事实，后台返回值不改变执行输入。
Session/Turn metadata 在准备阶段由 Normalization / Selector Plugin 生成，请求 URL、headers、参数由 Executor Plugin 构造。

Hook 不持有 TurnControl、runtime、metrics writer 或 result sink。metadata 不作为调度命令。
Fact Hook 可延迟、丢观察事件、独立失败；正式测量、取消、重试、场景判定与持久化均不依赖它。
后台 worker 是同一事件循环中的协程；Hook 必须自行将阻塞 I/O 或重计算移出事件循环。

`hooks/` 只放具体实现，每个 Hook 一个模块；`__init__.py` 仅声明包用途。
`pipeline/hooks.py` 定义 HookContext、LifecycleHook、HookSpec、HookRegistry，并负责默认注册与外部 Hook 加载。
`runtime/events.py` 负责事件分发、拦截字段校验、后台 worker 与清理。
新增 Hook 从 `perf_benchmark.pipeline.hooks` 导入契约和注册类型。
内置 `hooks/request_parameters.py` 注册 `request-parameters`，每个 Trial 开始前调用一次，
按字段覆盖 request_parameters；嵌套值整项替换。Executor Plugin 在 create_runtime(trial, ctx)
读取这些值并按协议校验、应用，公共 HTTP/Duplex 传输层不解释协议参数。Chat 已实现该路径。
请求默认值通过 Executor settings 配置，Trial 级覆盖通过 Hook 配置：

```yaml
hooks:
  events:
    trial.before_start:
    - hook: request-parameters
      settings:
        parameters:
          stream: false
          temperature: 0.1
          think: false
pipeline:
  executor:
    plugin: openai-chat
    settings:
      base_url: http://127.0.0.1:11434
      model: qwen3.5:0.8b
      stream: true
      request_defaults:
        max_tokens: 50
```

Trial 覆盖值在创建 runtime 时复制，request_defaults 每次构造请求时复制，嵌套参数修改不会
泄漏到其他 Trial 或后续请求；messages 正文由数据集与会话上下文提供。
完整八阶段示例见 [openqa-non-stream.yaml](../examples/openqa-non-stream.yaml)，其中使用本地 Ollama。

## 结果和配置

领域层级仍为 Run → Trial → Session → Turn。Attempt 通过 `(turn_id, attempt)` 标识事实。
SQLite schema 5 / standard-window-v4 拒绝旧文件；每次 Run 以一个 SQLite 数据库作为唯一权威持久化结果，
派生报告通过 ResultReader 读取。独立离线命令的数据集与画像输出遵循其自身契约。
输出事件来源统一标记 protocol_output_event。DecodedContent.output_kind 声明 text/audio/其他类型；
非文本输出的 TTFT、TPOT、ITL 和 prefill/decode throughput 保持 unavailable（non_text_output），
不会把音频输出事件当 token。非流式 Chat 仍使用 non_streaming_response。
ResultReader.attempt_records 独立读取每次尝试。Turn 主指标使用最终 Attempt；turn_total_duration 包括
准备、准入等待与重试。attempts/retries 按最终 Turn 的 request-start cohort 计数；failed_attempts、
cancelled_attempts、policy_cancelled 按每次 Attempt 的实际 request-start cohort 计数。

expected_status / expected_http_status 只判断场景预期，不改写实际请求状态或成功率。
任一已配置预期未满足使上层执行失败；预期故障不使 Run 失败，也不算成功请求。底座、inline Hook 或核心事实
处理故障使 Run 失败；后台 Hook 失败只记录日志和计数。没有场景配置时按普通请求终态收口。

在原有完整八阶段配置中替换 Scheduler settings：

```yaml
scheduler:
  plugin: single-turn-closed-loop
  settings:
    max_concurrency: [1, 2, 4]
    repetitions: 2
    stop: {session_count: 1000}
    on_exhausted: cycle
    retry:
      max_attempts: 3
      delay_s: 0.2
```

取消场景的完整示例为 `examples/openqa-output-cancel.yaml`。每个 Turn 到第三个业务输出后取消，
只有实际发生取消才满足预期。正式协议实现仍仅交付 Chat；其他协议由生产模板与最小测试适配器验证。

运行环境为 Python ≥3.11、aiohttp ≥3.14.1（沿用已锁定版本），使用 asyncio.timeout 和 Payload.close。

验收：`uv lock --check`、`uv run pytest`；核心物理行数门槛自动包含在测试中，统计口径与结果见
[本轮验收报告](plugin-refactor-results.md)。
