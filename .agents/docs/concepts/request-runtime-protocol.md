# RequestSpec 之后：协议处理、打流调度、Retry/Cancel

> 从 `HttpRequest` 已构造完成开始：各协议如何编解码、请求如何打出、Session/Turn 如何调度、多轮/重试/取消中间有哪些产物与队列，以及 Plugin 与底座的接缝。  
> 上接：[`canonical-to-request-body.md`](canonical-to-request-body.md)（Canonical → HttpRequest）。  
> 图：本地 `archify/request-runtime-protocol.html`（生成图，不入库）。

## 1. 总览

`HttpRequest` 构造完之后，**所有协议走同一条客户端环**：

```text
RequestSpec
  → Protocol Encoder.encode → HttpRequest
  → Middleware → AioHttpTransport.send
  → HttpResponseChunk* → Decoder → ResponseEvent*
  → ResponseEventAccumulator → RequestResult
  → Host Events → Fact Ingestion → 指标投影
```

流式 / 非流式、Chat / Embedding / Rerank / Audio 的差异几乎全部落在 **Encoder 写什么 body** 与 **Decoder 怎么吃字节**；传输层与 `LoadEngine` 调度层不感知协议方言。

**重要事实**：仓库当前 **没有 Anthropic 协议插件**。协议由
`plugins/host/discovery.py` 发现：`openai-chat`、`openai-responses`、
`openai-completions`、`openai-embeddings`、`openai-rerank`、`openai-multimodal`、
`openai-audio`、`mistral-chat`、`mindie`、`kts`。

---

## 2. 协议矩阵：各自处理什么

| 插件 id | 输入 kind | Endpoint（典型） | Body | 流式 | 媒体 | Decoder 特点 |
|---------|-----------|------------------|------|------|------|--------------|
| `openai-chat` | chat | `/v1/chat/completions` | JSON `messages` | optional | image（content parts） | SSE `[DONE]` / 整包 JSON |
| `openai-multimodal` | chat | 同上 | 同上 | optional | image+audio+video | **同 chat 栈**；能力声明更宽 |
| `mistral-chat` | chat | 同上 | 同上 | optional | 无 | 同 chat 栈 |
| `mindie` / `kts` | chat | 同上 | 同上 | optional | 无 | 同 chat；mindie 可加 `x-request-id` |
| `openai-completions` | completion | `/v1/completions` | JSON `prompt` | optional | 无 | `choices[].text` |
| `openai-responses` | chat | `/v1/responses` | JSON Responses 形状 | optional | image | 类型化 SSE；终端是 `response.completed`（无 `[DONE]`） |
| `openai-embeddings` | embedding | `/v1/embeddings` | JSON | **unsupported** | 无 | 只抽 `usage`；**丢弃向量** |
| `openai-rerank` | rerank | `/v1/rerank` | JSON | **unsupported** | 无 | 同 VectorDecoder |
| `openai-audio` | audio | `/v1/audio/transcriptions` | **multipart** | optional | audio 文件 | 流式走 chat SSE；非流式可走顶层 `text` |
| Anthropic | — | — | — | — | — | **未实现** |

### 2.1 流式 vs 非流式

两端共用 `AioHttpTransport` 的 `response.content.iter_any()`。分叉只在 Decoder：

| | `stream=True` | `stream=False` |
|--|---------------|----------------|
| Encode | body 里 `"stream": true`（常带 `stream_options.include_usage`） | `"stream": false` 或向量 API 省略 |
| `feed` | `SSEFramer` 逐帧解析 → `TextDelta` / `UsageReceived` / … | 字节进 `_buffer`，返回 `[]` |
| 终端 | Chat 族：`[DONE]`；Responses：`response.completed` | `finish` 解析一整份 JSON |
| TTFT / first_output | 第一个非空 delta（或 tool call） | 在 `finish` 时设置（≈ E2E） |

Chat 族核心实现：`plugins/protocol/common/chat_runtime.py`（`OpenAIChatEncoder` / `Decoder` / `Client`）。

### 2.2 Embedding / Rerank

- 共用 `plugins/protocol/common/vector_runtime.py` 的 `VectorDecoder`。
- **不保留** embedding 向量或 rerank 排序列表；只保留 `usage.prompt_tokens`。
- `completion_tokens=0` → 公式侧无 TPOT / decode throughput；`first_output` 在 finish → TTFT ≈ E2E。
- 作用：压测关心延迟与吞吐，不关心向量内容。

### 2.3 多模态 / 语音 / 视频

| 形态 | 怎么承载 |
|------|----------|
| 多模态图文音视频 | **不是**独立协议运行时；`openai-multimodal` 复用 chat Encoder，经 `protocols/media.py` 把 `MediaReference` 编成 `image_url` / `input_audio` / `video_url` data-URI parts |
| 语音转写 | `openai-audio`：**唯一**走 `MultipartBody` + `MultipartFile` 的协议；payload 必须在 Attempt 前 prefetch 好 |
| 视频 | 无独立 `/v1/video` 插件；仅作为 multimodal chat 的 `video_url` part |

媒体字节禁止在请求事件循环里现场读盘（`payload is None` 会失败）——这是为什么上游有 localize + prefetch。

### 2.4 Mistral（及 MindIE / KTS）

与 OpenAI Chat **同一套** Encoder/Decoder/Client。差异在：

- 插件声明的 `capabilities` / 默认 target path
- 少量 header / 兼容字段（如 mindie 的 request id）

它们不是“另一套 HTTP 语义”，而是 **同一 wire 方言上的 Activation 变体**。

---

## 3. 请求如何打流：底座调度环

HTTP 打流不是线程池 worker，而是 **一个 Trial 内的 asyncio 调度环**：

```text
LoadExecutor → TrialPhaseExecutor → LoadEngine.run_trial(TrialInput)
  → 准入 / 派发 → AttemptLifecycle.start
  → asyncio.create_task(execute) → client.execute(spec, observer)
  → transport.send → iter_any → decode → RequestResult
```

| 层 | 模块 | 角色 |
|----|------|------|
| 进程宿主 | `application/run/worker.py` | OS 进程级 RunWorker，不是 HTTP worker 池 |
| Trial 调度 | `engine/kernel/load_engine.py` | 唯一调度环（ADR-0002） |
| Attempt | `engine/kernel/attempt_lifecycle.py` | 每个 Attempt 一个 `asyncio.Task` |
| 协议客户端 | `OpenAIChatClient.execute` 等 | Encode → send → decode |
| 传输 | `protocols/transport.py` `AioHttpTransport` | 共享 `aiohttp.ClientSession`；`_active[attempt_id]` 供 cancel |

独立请求路径：`_apply_trial_admission` → `make_spec` → `start`。  
Session Turn 路径：`_dispatch_trial_turn` → 同一 lifecycle，带 `session_id` / `turn_id`。

---

## 4. Session / Turn 怎么调度

`limits.max_active_sessions > 0` → `SessionTrialState`，否则 `IndependentTrialState`。  
Workload Plugin **不直接调度**；它编译出 `WorkloadCompilation` + **私有 Component 清单**（arrival / admission / ready-selection / think-time / context / error），由底座 `ResolvedSchedulingPolicy.decide` 消费。

### 4.1 Session 运行时队列（关键产物）

文件：`engine/kernel/session_runtime_state.py`

| 结构 | 类型 | 装什么 |
|------|------|--------|
| `_buffered` | `deque[_BufferedSession]` | 尚未激活的 Session 单元 |
| `_active` | `dict[session_id, _ActiveSession]` | 活跃会话上下文与当前 turn |
| `_ready` | `deque[CandidateRef]` | 可立刻派发的 Turn |
| `_thinking` | heap `(due_ns, seq, CandidateRef)` | think-time 延迟后的 Turn |
| `_reselection_ready` / `_preferred_ready` | `set` | 连续性重选 vs **Retry 优先**（ADR-0076） |
| `_attempts` | `dict[dispatch_sequence, RuntimeAttempt]` | 在飞 HTTP Task |
| `_replacement_sources` | `deque[str]` | 结束后可替换的 session id |

主路径：

```text
buffered SESSION
  → ActivateSession → active + 首个 TURN ready
  → DispatchTurn → begin_turn → Attempt RUNNING
  → 完成 → RetryRequest | AdvanceSession | EndSession | AbortTrial
  → think-time heap → activate_due → 再入 ready
```

Invariant：每个 Session **同一时刻最多一个在飞 Turn**；Turn 序保持；Preferred Ready 优先于普通 Ready。

### 4.2 Independent 侧队列

| 结构 | 作用 |
|------|------|
| `_buffered` | 预准入单元 |
| `_deferred` | 按 `due_ns` 延迟准入 |
| `_retries` (`RetryQueue`) | 逻辑请求重试堆 |
| `_attempts` | 在飞 Attempt |

Arrival 模式（`ArrivalMode`）：`CAPACITY` / `PERMIT` / `CANDIDATE_DUE`。

### 4.3 调度命令（底座产物）

`decide_trial_progress` 校验后的命令包括：`ActivateSession`、`DispatchTurn`、`AdmitRequest` / `DeferRequest` / `RejectRequest`、`RetryRequest`、`AdvanceSession`、`EndSession`、`AbortTrial`、`CompleteRequest`。

---

## 5. 多轮对话

两层含义不要混：

1. **数据集视图（ADR-0069）**  
   - Session View：有序多轮；  
   - Request View：整段对话压成「前缀 + 最后一轮用户」——中间轮不是独立请求。

2. **运行时多轮**（Session Workload）  
   - `activate` 设定 `next_ordinal` / `end_ordinal`（可 `skip_first_turn`、`max_request_turns`）  
   - `WorkloadFeed.fetch_turn_async` 取下一 `Turn`  
   - Context Policy：`RecordedContextPolicy`（发录制输入）或 `AppendActualOutputPolicy`（把真实 assistant 输出追加进 `ContextState.messages`）  
   - 成功 → `record_turn_success` → 若还有轮次 → `advance_turn` + think-time

**身份**：每个 Turn 一个逻辑 `request_id`（跨 retry 不变）；每次 Attempt 新 `attempt_id` / `attempt_ordinal`。

---

## 6. Retry 与 Cancel

### 6.1 Retry（ADR-0085：逻辑请求级）

| 项 | 说明 |
|----|------|
| 配置 | Workload 上的 `RequestRetryConfig` → `RequestRetryPlan` |
| 判定 | `error_code ∈ reasons` 且 `attempt_ordinal < max_retries` → `RetryRequest` |
| Independent | 进 `RetryQueue`，到期后同 `request_id`、抬高 `attempt_ordinal` 再派发 |
| Session | `record_request_retry`：不 advance、不 reselection；候选进 Preferred Ready + backoff |
| 事件 | 非终态 Attempt：`logical_terminal=False`；发 `RequestRetried`；最终 Attempt 才 `logical_terminal=True` |
| Cancel 阈值 | **每次 retry 重新采样** attempt 级 cancellation 阈值 |

Session 重试耗尽后走 `SessionErrorAction`：`END_SESSION` / `SKIP_TURN` / `ABORT_TRIAL`。

### 6.2 Cancel

| 种类 | 机制 |
|------|------|
| 响应流策略取消 | `CancellationPlan` → `AttemptCancellation`（chunk 阈值和/或时间阈值）→ `run_cancellable_attempt` 与 `client.execute` 竞速 → `client.cancel(attempt_id)` |
| Transport cancel | `AioHttpTransport.cancel`：关 response（`CONNECTION_CLOSE`）或仅本地取消任务；共享 session 保留 |
| Trial abort | `AbortTrial` / drain 超时 → `DrainTimeoutError` |

Outcome：`RequestOutcome.CANCELLED`，`error_code="response-stream-policy"`（策略取消时）。

生命周期（独立请求）：  
`READY → ADMISSION_PENDING → ADMITTED → SCHEDULED → IN_FLIGHT → [STREAMING] → SUCCEEDED|FAILED|TIMED_OUT|CANCELLED`。

---

## 7. 中间产物与队列一览

### 7.1 类型链

```text
PreparedWorkload (parquet units/turns)
  → ExecutionSequence / Turn / RequestTemplate / ModelInput
  → RequestSpec          # 逻辑+Attempt 身份
  → HttpRequest          # url/headers/json|multipart
  → HttpResponseChunk
  → ResponseEvent*       # FirstOutput / TextDelta / Usage / Completed
  → RequestResult
  → Host Events → PersistedFactIngestion → 投影/报表
```

### 7.2 队列 / 通道

| 名称 | 位置 | 载荷 |
|------|------|------|
| `WorkloadFeed._queue` | `application/preparation/workload_feed.py` | `ExecutionSequence` deque + `asyncio.Condition` |
| Session `_ready` / `_thinking` / `_buffered` | `engine/kernel/session_runtime_state.py` | Session/Turn 候选 |
| Independent `_deferred` / `_retries` | Independent state | 延迟准入 / 重试 |
| `_attempts` | `TrialRuntimeState` | `attempt_id` → `asyncio.Task` |
| Transport `_active` | `AioHttpTransport` | `attempt_id` → 在飞 response/task |
| `EventPublisher` | engine/application | 类型化 Host Events |
| `PersistedFactIngestion.queue` | `results/ingestion.py` | 事件信封 → SQLite |
| Telemetry `_queue` | `application/observability/telemetry.py` | `TelemetrySample`（含 `QueueSampled`） |
| Loopback（可选） | `core/runtime_loopback.py` | 跨进程 `_commands` / `_events` |

---

## 8. Plugin 接缝：哪里该抽象、怎么连底座

权威：`plugins/host/contracts.py` 的 `CANONICAL_CONTRACT_TYPES` + ADR-0082。

### 8.1 已是 Catalog Plugin 的接缝

| 契约 | 类型 | 底座怎么用 | 产物 |
|------|------|------------|------|
| **protocol** | `ProtocolProvider` | `build_client` → `RuntimeAdapter.execute/cancel` | HttpRequest ↔ ResponseEvent；不拥有调度 |
| **workload** | `WorkloadCompilation` | 冻结调度配置 + **私有 Component manifest** | 不跑热路径；只编译 |
| **selection** | `SelectionCompilation` | 选型装配 Prepared Workload | 运行前制品，不参与打流 |
| **dataset** | `DatasetConfig` / Dataset Plugin | Preparer 归一化 | Canonical / Prepared Dataset |
| **loader** | Loader Plugin（非 Activation） | 按 path 自动分派物理 IO | `ProfileInputBatch` 流 |
| **exporter / reporter / result-sink** | Delivery | 读投影渲染/落库 | 报表文件 / sink 写入 |
| **telemetry / analyzer** | Observation | 旁路采样 / 事后分析 | 诊断，非事实权威 |
| client-health / target-diagnostics / host-telemetry | 诊断契约 | 在线健康与主机遥测 | 诊断 |

### 8.2 私有 Component（Workload 编译产物，不是独立 Catalog 插件）

由 Workload Plugin 在 `component_manifest` 里声明，底座注入：

- `ArrivalSequencePolicy`
- `IndependentAdmissionPolicy` / `SessionAdmissionPolicy`
- `ReadyCandidatePolicy`
- `ThinkTimePolicy`
- `ContextPolicy`
- `ErrorPolicy`

**为什么不升格为独立 Plugin**：它们与某一 Workload 语义强绑定；升格会让 Activation 爆炸，且调度环需要同步、确定性决策。

### 8.3 协议侧可扩展点（加新协议时）

实现一个 Protocol Plugin 通常只需：

1. `*Encoder.encode(spec, target) → HttpRequest`
2. `*Decoder.feed/finish → list[ResponseEvent]`
3. `*Client(OpenAIChatClient)` 设 `encoder_type` / `decoder_type`（或自建 `execute`）
4. `ProtocolPluginFactory` / `protocol_descriptor` 注册 `ProtocolProvider`

底座保证不变的部分：Attempt 生命周期、cancel 竞速、事件入账、指标公式（消费 `RequestResult` 偏移与 token）。

### 8.4 明确不该拆成 Plugin 的底座

- `LoadEngine.run_trial` 调度环  
- `AttemptLifecycle` / cancellation 竞速  
- `AioHttpTransport`（可换实现，但应是底座 `RuntimeAdapter` 后的传输，而非每个协议一份）  
- Fact Ingestion 与 metric projection 权威路径  

---

## 9. 关键文件索引

| 主题 | 路径 |
|------|------|
| 协议名册 | `perf_benchmark/plugins/host/discovery.py` |
| Chat 共用栈 | `plugins/protocol/common/chat_runtime.py` |
| Vector 解码 | `plugins/protocol/common/vector_runtime.py` |
| 契约 | `plugins/host/contracts.py` |
| 传输 / SSE / HTTP | `protocols/transport.py`, `sse.py`, `http.py` |
| 运行时类型 | `core/runtime.py`, `core/models.py` |
| 调度 | `engine/kernel/load_engine.py`, `engine/kernel/session_runtime_state.py`, `engine/kernel/trial.py` |
| Attempt / Cancel | `engine/kernel/attempt_lifecycle.py`, `engine/policies/cancellation.py` |
| Feed | `application/preparation/workload_feed.py` |
| ADR | `0002`, `0069`, `0076`, `0082`, `0085` |

---

## 10. 和上一篇文档的边界

| 文档 | 覆盖 |
|------|------|
| `canonical-to-request-body.md` | Canonical → Prepared → Selection → RequestSpec → **HttpRequest body** |
| **本文** | **HttpRequest 之后** → 协议差异 → 打流/Session/Turn → Retry/Cancel → 事件入账 → Plugin 接缝 |
| `result-persistence-export.md` | **RequestResult 之后** → 事实持久化 → 统计投影 → 导出/Sink |
