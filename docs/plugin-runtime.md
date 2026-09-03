# Plugin、Hook 与公共执行模板

Plugin 提供阶段能力与策略，Hook 修改白名单输入或观察不可变事实，底座执行操作并维护状态和资源。
所有阶段接口位于 `pipeline/contracts.py`；显式注册、`settings_schema` 和 `create_registry()` 导入规则不变。

## 八个阶段

| Stage ABC | 必须实现 | 可复用模板 |
| --- | --- | --- |
| LoaderPlugin | open(run, ctx) | DatasetSource 批读取与资源管理 |
| NormalizationPlugin | transform(source, run, ctx) | AdapterNormalization：只实现 normalize_record |
| SelectorPlugin | select(source, run, ctx) | MetadataSelector：只实现 select_metadata |
| ExecutorPlugin | create_runtime(trial, ctx) | HttpExecutorPlugin、DuplexExecutorPlugin |
| SchedulerPlugin | schedule(trials, ctx) | SessionScheduler |
| MetricsPlugin | bind(run, ctx, publish_results=...) | AsyncBatchWriter；事实、公式和聚合由插件实现 |
| SaverPlugin | open(run, ctx) | AsyncBatchWriter；持久化和 ResultReader 由插件实现 |
| ExporterPlugin | export(run_id, reader, ctx) | 仅依赖 ResultReader |

基类的必需方法使用 `abstractmethod`。默认模板的策略方法可以只覆盖所需部分。
没有统一空 StagePlugin、Factory 中转、自动发现或旧接口兼容路径。

## HTTP 适配器

继承 `runtime.http_executor.HttpExecutorPlugin`，实现：

```python
def build_request(self, turn, history, options, ctx) -> HttpRequestSpec: ...
def create_decoder(self, request) -> ResponseDecoder: ...
```

`options` 包含本 Executor 的 settings、当前 Session 和 attempt 编号。`history` 只包含本 Session
允许保留的 continuation。`HttpRequestSpec` 保存 URL、headers、小型 parameters、method、响应
mode（json/sse/binary）和 streaming 标记。`build_body(spec)` 在线程中、请求 Hook 之后调用，
可以返回 PreparedBody、aiohttp JsonPayload、FormData 或 bytes。FormData 必须每次打开新的文件。
parameters 是请求 body 中的小型字段；messages、音频等正文内容不能放入其中。
Chat 继续将 mmap view 放入 PreparedBody.segments，避免重新复制完整请求。

request.before_send 可以修改 model、temperature、max_tokens、stream、ignore_eos、thinking、stream_options 等字段。
Chat 在 Hook 完成后根据最终 stream 选择 JSON/SSE decoder 与计时模式；stream=False 会移除 stream_options。
流式请求的 include_usage 默认 True，但尊重 Hook 或 request_defaults 显式设置的 False。
ignore_eos、thinking 等扩展字段按原结构透传，服务端支持哪些名称与取值由具体协议决定。
已声明 fixed/natural 的数据集仍校验输出长度与 EOS 约定，Hook 不能悄悄改变该测试语义。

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

HttpExecutorRuntime 拥有请求 Hook、异步准备任务、aiohttp 传输、超时、最早可观测接收时间戳、
有界解码池、取消与资源释放。每次 Attempt 都有新的 decoder 和发送资源。Runtime 返回 AttemptResult，
不修改 Turn.measurements。request Hooks 每次 Attempt 恰好一次；首次准备在进入 ready window 前完成。

## Duplex 适配器

继承 DuplexExecutorPlugin，仅实现 `create_adapter(session, settings)`。每个 Session 的 DuplexAdapter
实现 build_request、inputs、decode_event、create_decoder、cancel；initialize 默认无消息。

build_request 返回 DuplexRequestSpec。runtime 设置 `(turn_id, attempt)` key。inputs 返回 text/bytes
消息的异步生成器（async def + yield，底座负责 aclose）；decode_event 在解码 worker 返回 `(key, protocol_frame)`，底座先过滤其他 Attempt
的事件，再调用当前 decoder。cancel 编码取消生成及上下文截断消息，协议 decoder 必须识别最终确认。

收发并行，连接按 Session 持有。取消先停止输入，再发送取消/截断消息，等待同 Attempt 的终止确认。
`cancel_timeout_seconds` 默认 2 秒；未收到确认、主动断开或传输失败时标记不可恢复，拒绝后续发送。
取消当前生成与 close_session 分离。持久连接的 URL/headers 不能在后续 Attempt 修改；请求参数仍逐次
经过 Hook。测试适配器验证了发送尚未结束时接收、取消、迟到事件过滤及播放位置截断。

## Scheduler 和 TurnControl

SessionScheduler 可覆盖 trial_specs、admit_session、admit_attempt、plan_attempt、retry_delay、next_turn、run_turn。
trial_specs 的多个 Trial 严格串行。默认 worker 与 ready window 的容量都是并发数 C。

`run_turn(turn, control, ctx)` 必须等待并返回实际 control 结果。control 的基本操作：

- `await send()`：当前 Turn 的第一次 Attempt；重复发送或重开终态 Turn 会失败。
- `await retry(delay)`：只允许在失败 Attempt 完成、runtime 可恢复且 Turn 尚未结束时执行。
- `cancel(reason)`：取消当前等待或执行；默认不重试，并停止 Session。全局取消停止后续准入。

默认 retry.max_attempts=1（含首次），启用重试后 retry.delay_s 默认 0.2 秒。默认重试连接错误、超时、
临时断流和 HTTP 429/502/503/504，包括已有部分输出的失败。重试期间保留 Session 名额，in_flight 为 0。
失败输出不进入重试上下文。自定义 retry_delay 可以显式允许其他服务错误，例如首次故意错误 model 的 400。
请求修改通过 request.before_send Hook 完成，事件带 attempt 编号；Hook 异常直接使工具执行失败。

plan_attempt 返回 AttemptPlan。首版触发条件为 after_outputs 或 after_first_output_ms（二选一），
动作 action 为 cancel 或 fail（客户端主动断开）。解码 worker 判断输出计数，单个计时器判断首输出后的
时间条件，不依赖后台 Hook。网络分片、usage-only、role 和空 delta 不算有效业务输出，更不视作 token。
触发后仍保留实际执行取消前已经到达的输出事实。Attempt 保存 plan、trigger_ns、decision_ns、applied_ns。

next_turn 返回 NextTurn(proceed, retain_partial)。默认只在成功后继续；continue_on_cancel 可启用取消后继续，
retain_partial 控制 live continuation。无效的未完成工具调用不能保留；snapshot/recorded 仍使用录制输入。
未执行 Turn 保持 pending，不写成失败请求。

## Hook 权限

| Event | 可修改字段 |
| --- | --- |
| run.before_start / trial.before_start | name、metadata |
| session.before_start / turn.before_execute | metadata |
| request.before_send | URL、headers、不含 messages 的小型 parameters（≤64 KiB） |
| Fact events | 后台观察不可变 snapshot |

Hook 不持有 TurnControl、runtime、metrics writer 或 result sink。metadata 不作为调度命令。
Fact Hook 可延迟、丢观察事件、独立失败；正式测量、取消、重试、场景判定与持久化均不依赖它。

`hooks/` 只放具体实现，每个 Hook 一个模块；`__init__.py` 仅声明包用途。
`pipeline/hooks.py` 定义 HookContext、LifecycleHook、HookSpec、HookRegistry，并负责默认注册与外部 Hook 加载。
`runtime/events.py` 负责事件分发、拦截字段校验、后台 worker 与清理。
新增 Hook 从 `perf_benchmark.pipeline.hooks` 导入契约和注册类型。
内置 `request-parameters` Hook 的生产实现位于 `perf_benchmark/hooks/request_parameters.py`，
已在默认 HookRegistry 注册。通过下面的 events 配置启用，无需配置 modules 或 manifests：

```yaml
hooks:
  events:
    request.before_send:
      - hook: request-parameters
        mode: inline
        settings:
          parameters:
            stream: false
            temperature: 0.1
```

只覆盖列出的参数，嵌套对象整体替换；配置和每次调用均复制嵌套值，修改不会泄漏到后续请求。
messages 不允许通过该 Hook 替换。所有 Hook 完成后，Executor Plugin 仍校验最终参数并可拒绝。
完整八阶段示例见 [openqa-request-hook.yaml](../examples/openqa-request-hook.yaml)，其中使用本地 Ollama。

## 结果和配置

领域层级仍为 Run → Trial → Session → Turn。Attempt 通过 `(turn_id, attempt)` 标识事实。
SQLite schema 4 / standard-window-v3 拒绝旧文件；每次 Run 以一个 SQLite 数据库作为唯一权威持久化结果，
派生报告通过 ResultReader 读取。独立离线命令的数据集与画像输出遵循其自身契约。
输出事件来源统一标记 protocol_output_event。DecodedContent.output_kind 声明 text/audio/其他类型；
非文本输出的 TTFT、TPOT、ITL 和 prefill/decode throughput 保持 unavailable（non_text_output），
不会把音频输出事件当 token。非流式 Chat 仍使用 non_streaming_response。
ResultReader.attempt_records 独立读取每次尝试。Turn 主指标使用最终 Attempt；turn_total_duration 包括
准备、准入等待与重试。attempts/retries 按最终 Turn 的 request-start cohort 计数；failed_attempts、
cancelled_attempts、policy_cancelled 按每次 Attempt 的实际 request-start cohort 计数。

expected_status / expected_http_status 只判断场景预期，不改写实际请求状态或成功率。
任一已配置预期未满足使上层执行失败；预期故障不使 Run 失败，也不算成功请求。底座、Hook 或事实处理故障
始终使 Run 失败。没有场景配置时按普通请求终态收口。

在原有完整八阶段配置中替换 Scheduler settings：

```yaml
scheduler:
  plugin: closed-loop
  settings:
    concurrency: 2
    retry:
      max_attempts: 3
      delay_s: 0.2
```

取消场景的完整示例为 `examples/openqa-output-cancel.yaml`。每个 Turn 到第三个业务输出后取消，
只有实际发生取消才满足预期。正式协议实现仍仅交付 Chat；其他协议由生产模板与最小测试适配器验证。

运行环境为 Python ≥3.11、aiohttp ≥3.14.1（沿用已锁定版本），使用 asyncio.timeout 和 Payload.close。

验收：`uv lock --check`、`uv run pytest`；核心物理行数门槛自动包含在测试中，统计口径与结果见
[本轮验收报告](plugin-refactor-results.md)。
