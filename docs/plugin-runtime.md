# 八 Stage Plugin Runtime 契约

本文定义 Stage Plugin 作者可依赖的公开边界，以及公共 Host 必须独占的生命周期、测量和资源
责任。接口源码按 Stage 位于 `perf_benchmark/pipeline/contracts/<stage>.py`，跨阶段不可变事实位于
`facts.py`，结果读取视图位于 `results.py`；稳定名称统一从
`perf_benchmark.pipeline.contracts` 导入。

## 先判断变化属于哪里

同一公开契约下新增仓内实现，是局部变化，只应修改：

1. `perf_benchmark/plugins/<stage>/<plugin>/`；
2. `perf_benchmark/plugins/__init__.py` 中 catalog 的一行显式导入；
3. 该 Plugin 的 conformance/行为测试；
4. 可选示例配置。

只有改变以下合同，才允许形成 contracts → runtime → metrics → schema/reader 的受控纵向改动：

- 领域事实：`Run -> Trial -> Session -> Turn` 或 Attempt/调度/场景的正式事实；
- 生命周期：状态转换、资源所有权、取消、retry、drain、release/close 时机；
- 测量合同：打点位置、公式、单位、统计分母、窗口、availability 或 unavailable reason。

协议字段、数据集格式、选择规则、负载组合、存储介质和展示样式，在现有契约能表达时都属于
单 Stage 变化。不得让其他 Stage 通过 `Mapping[str, Any]`、`getattr` 或私有字符串键补充解释。

## 注册、解析与绑定

注册装饰器必须同时声明 factory 和严格 parser：

```python
@register_plugin(
    stage="exporter",
    name="example",
    description="Example exporter",
    settings_parser=parse_settings,
)
class ExampleExporter:
    def __init__(self, settings: ExampleSettings) -> None:
        self.settings = settings
```

`settings_parser(raw)` 负责拒绝未知字段、类型检查、默认值和规范化。若返回 dataclass，它必须是
frozen dataclass。Registry 会递归冻结 mapping、list/tuple、set 和 frozen dataclass，然后将解析值
原样传给 class/factory。parser 不能只做校验后让 factory 再读取 raw settings。

`PluginSpec` 只保存 `name`、`stage`、`description`、`settings_parser` 和 `factory`。
`StageBinding` 保存 spec、冻结 settings 和已创建 Plugin。Exporter 使用一组 binding：
console 始终是第一个，其后是 `pipeline.exporter.plugins` 中的附加导出器。Coordinator 先完成
全部 Stage 选择的 resolve、parse 和 freeze，再创建全部 Plugin；全部 binding 成功后，才创建 Run、Hook dispatcher、
BlobStore、SQLite 或网络资源。

可用实现只由 `plugins.create_registry()` 的显式 import catalog 决定。配置只选择已登记实现；没有
entry point、自动扫描、class path、manifest、别名、导入 fallback 或第二套 Args registry。

## 窄 Context

Plugin settings 通过构造器注入，不放在 Context。没有通用 `StageContext`。

| Context | 可见服务 |
| --- | --- |
| `LoaderContext` | `base_dir`、cancellation |
| `NormalizationContext` | `base_dir`、cancellation、seed |
| `SelectorContext` | cancellation |
| `ExecutorContext` | cancellation、可选质量捕获、`capture_response_frames` |
| `SchedulerContext` | cancellation |
| `MetricsContext` | cancellation |
| `SaverContext` | `base_dir`、cancellation |
| `ExporterContext` | `base_dir`、cancellation |

`RunContext` 只保存七个单选 `StageBinding`、Exporter binding 组和 Coordinator 组装所需的公共服务，不保存供 Plugin 任意读取
的原始 Run config。跨 Stage 只传公开值对象和冻结 facts。

## 八个 Stage 的稳定接口

### Loader

```python
class LoaderPlugin:
    async def open(self, ctx: LoaderContext) -> RawBatchSource: ...
```

`RawBatchSource` 和 Host 暴露的 `DatasetSource` 必须提供非空字符串 `fingerprint`，表示当前
打开的源数据快照；源数据、顺序或解释方式变化必须改变身份。HF Loader 直接使用已准备
Dataset 的指纹，不自行推断 Hub 版本。Host 启动时验证该值。完整数据准备按此身份、三个
Stage 配置、seed、tokenizer 资产和实现身份跨 Run 缓存；命中时不调用 Normalization 的
`prepare/normalize_batch` 或 Selector。Normalization/Selected 的 session_id、turn_id 是源身份，
实际执行身份仍由当前 Trial 构造。扩展必须使这些转换只依赖显式配置、源快照和 seed。

Plugin 拥有具体数据源、文件/Hub 解析、cache、split 和 `batch_rows`。返回的同步
`RawBatchSource` 提供 `schema`、`batches()` 和 `close()`。

`LoaderHost` 校验 Arrow schema 和保留列冲突，逐 batch 使用一次 `asyncio.to_thread`，检查所有
batch schema 一致，追加全局稳定 `__perf_source_order`，保证 source 只能消费一次，并统一处理取消
和关闭。Plugin 不生成 `source_order`，也不解释 Session、Turn、created 或排序。

### Normalization

```python
class NormalizationPlugin:
    @property
    def tokenizer_path(self) -> str | None: ...

    def normalize_batch(self, batch: RecordBatch) -> Iterable[TurnDraft]: ...
```

Plugin 只把源记录映射为 `TurnDraft`，定义 session/turn identity、`turn_order_key`、输入种类、上下文
模式和 payload 值。`NormalizationHost` 校验 Draft、source order、token plan 和 metadata；公共
tokenizer 批量执行缺失计数，把请求/recorded response 序列化到 BlobStore，并输出唯一的
`NORMALIZED_SCHEMA`。正文、ID 规范和 batch 线程边界都属于 Host。

独立逐行映射可复用 `RecordNormalizationPlugin`；它是公共 convenience contract，不包含某个
数据集的语义。

### Selector

```python
class SelectorPlugin:
    def select(self, table: Table) -> SelectionResult: ...
```

Plugin 返回按最终顺序排列的 int64 Arrow row indices 和整数 diagnostics。公共
`metadata_query()` / `selection_indices()` 提供 DuckDB metadata 查询 support。

`SelectorHost` 全量物化不含正文的 normalized table，校验 indices 类型、非空、范围和唯一性，
保证 Session/Turn 完整且顺序合法，生成最终 session/turn ordinal、counts 和
`SELECTED_SCHEMA`。Plugin 不自行组装最终 plans 或复制正文。

### Executor

```python
class ExecutorPlugin:
    async def create_runtime(
        self, trial: ExecutorTrial, ctx: ExecutorContext
    ) -> ExecutorRuntime: ...
```

正式交接对象是冻结的 `ExecutorTrial` 和 `AttemptInput`；runtime 的每个 Attempt 必须经过
`prepare_attempt -> execute_attempt -> release`，并提供 `prepare`、`close_session` 和 `close`。
`execute_attempt` 在协议响应事实冻结后交付结果，不等待具备复用条件的响应的连接清理；`release`
立即移交正文资源所有权，并可返回清理完成的 awaitable。Engine 用它归还单独的正文资源名额，
Trial `close` 必须等待所有清理完成。取消的 Attempt 仍等待自身连接和 buffer lease 释放。
`PreparedAttempt` 携带对应 input 与 `TurnRequestFacts`，`AttemptResult` 返回测量事实、usage、错误、
retryability、scenario 和可选 continuation，不直接修改 Turn。

`AttemptInput.cache_domain` 默认是 `formal`，原服务预热显式传入 `service_warmup`。
HTTP 请求的 salt、marker 和已有的 `cache_phase` 请求事实由同一个域映射派生。
正式执行、AgentX 图内 warmup 和主动缓存预热使用 `formal`。AgentX 的 `AttemptPlan.phase`
继续描述其 warmup/profiling 测量阶段。Session metadata 仅描述请求用途。

`ExecutorPlugin.build_cache_prefix(value, trial, token_count)` 在预检中生成独立 payload bytes。
默认实现拒绝该能力。Completions 从纯整数 prompt snapshot 截取原始 ID 序列，校验
`settings_for_trial(trial)` 合并后的参数。应用层负责选择 Session、去重、临时 BlobStore 和
发送时的一 token 输出预算。这个入口只做协议正文变换。

`ExecutionEngine` 独占状态收口、Attempt exactly-once release、Session/runtime close、取消和 live
continuation 生命周期。`runtime/http/request.py` 拥有公共请求参数合并、分段正文、异步准备任务、Trace 传播和正文释放。
具体 Plugin 拥有 URL、headers、body、JSON、`[DONE]`、usage、continuation 和协议完成语义；
Rust 公共 Host 拥有连接、HTTP 传输、socket 反压、原始 bytes 接收时间戳和资源释放。

五个 HTTP Executor 共用 `trial.before_start` Hook 的请求参数入口。内置 `request-parameters`
Hook 将 `settings.parameters` 写入 Trial 的 `request_parameters`。公共 HTTP 层接收这些冻结后的
参数，在请求准备时与协议生成字段合并。协议校验字段类型、数据集冲突和输出约束。
服务端字段名遵循协议，Chat/Completions 用 `max_tokens`，Responses 用 `max_output_tokens`。

内置逐记录 Normalization 读取源记录顶层可选 `headers` 字典，将其保存到临时 BlobStore；
Header 不进入请求 JSON body、metadata、Hook snapshot、SQLite 或派生结果。五个 HTTP Executor
将每条记录的 Header 与静态 `extra_headers` 增量合并，按大小写不敏感规则拒绝重复；
JSON/Arrow 的 null 值条目省略，不因不同记录的字段补齐而发送额外 Header。名称和非 null
值必须是合法 HTTP 字符串。`Content-Type`、`Content-Length`、`Host` 不允许外部设置；
API Key 列表和 Trace 管理的 Header 同样禁止冲突。retry 复用源记录 Header，API Key 独立重采样。

接收时间戳在 Hyper 响应层交出 bytes 时立即记录，早于 SSE/JSON、Hook、Metrics 和数据库。
协议解析继承该次读取时间。TTFT、ITL、TPOT、E2E 不包含随后发生的解析、Hook 或持久化延迟。
Chat 是否把该帧记为 streamed output 由 openai_chat decoder 按 vLLM #62341 决定：content-free 帧不推进 TTFT/ITL，渲染为 `""` 的 token 会。HTTP 200 的 Chat SSE 若带非空 `error`，或扁平 `object` 为 `error`（EvalScope [#1887](https://github.com/modelscope/evalscope/pull/1887) / v1.14，含旧 vLLM），该请求是协议失败，不记成功；`error: null` 不是这条失败。详见 [服务压测指标对照](serving-benchmark-metrics.md)。
公式、结束点和与 vLLM / SGLang bench 的差异见 [架构测量合同](architecture.md#响应测量合同)
和 [服务压测指标对照](serving-benchmark-metrics.md)。

标准 Metrics 的 `aisbench: true` 通过 `MetricsCapabilities.requires_response_frames` 请求帧时钟。
Trial Host 将该需求传给正式运行的 `ExecutorContext.capture_response_frames`。当前由 `openai-chat`
提供采集。请求起点沿用 `request_ns`。单行 `data:` 事件成功解析为 JSON 后，继承该帧结束处的
应用读取时间，单位为单调时钟纳秒。role、空 delta、内容、finish 和 usage 各占一个位置，
同一次 read 中的多帧保留相同的时间。AISBench 按空行分组，去掉首尾空白后若组首是
`id:` 或 `:` 则跳过整组，包括随后同组的 data。采集也跳过这组的时钟和 usage。
标准 Chat 仍处理组内 data。`[DONE]` 由 Chat decoder 单独处理。非流式 JSON 响应只记录最后一段正文的读取时间。

`ResponseTrace.response_frame_ns` 是按接收顺序排列的不可变整数 tuple，随 Attempt 交给
Metrics。每个 `AttemptFact` 持有该次尝试的帧时钟，最终 `TurnFact` 持有最后一次尝试的帧时钟。
未启用或 Executor 未提供时值为 `None`。已启用而没有解析到 JSON 时值为 `()`。
协议失败和取消保留已解析部分，JSON 错误对象本身有接收时钟，截断或格式错误的 JSON 只保留先前的点。
该对照适用于有完整空行分隔的响应。标准 framer 接受同组多条 data、其他字段和 data 混排，
而固定版本 AISBench 尝试将整组作为单个 JSON 解析。检测到这种布局，或组首 id/注释使 AISBench 跳过标准
Chat 的终止标记时，采集返回 `None`。空 `data:` 组也按不可对照处理。未终止的尾组、非法 UTF-8 及异常响应的成功判定仍分别遵循各自协议实现。
默认执行路径无需分配这组时间戳。开启时，原生数组和交接给 Metrics 的 tuple 仅含时间，
在本批消费后释放。标准输出样本和首内容取消触发继续使用 decoder 的输出组件掩码。

同一采集开关还向 `ResponseTrace`、`AttemptFact` 和最终 `TurnFact` 提供
`response_frame_usage`，它只记录该 Attempt 最后一个非空 usage 对象中的
`prompt_tokens` 和 `completion_tokens`，保留字段是否出现。空 usage 对象沿用前一次观察。
帧时钟已启用时，`None` 表示这次尝试没有收到非空 usage 对象，`{}` 表示收到的最后一个非空
usage 对象只有其他字段。计数显式为 JSON null 时该键对应 `None`，非负有符号 64 位整数保留原值。
其他类型、负数及超出范围的计数统一记为固定字符串 `"invalid"`，其原始值在 Rust 解码时丢弃。
Metrics 得到不可变映射，可以区分缺失与覆盖。标准 `usage` 继续逐帧合并各个有效计数。

Chat 配置本地对照 tokenizer 时，原生解码器才在已采集的帧上累积各 choice 的字符串
reasoning 和 content。流式读取 `delta`，非流式读取 `message`，非空 `reasoning_content` 优先于
`reasoning`。两个字符串在接收时钟冻结后交给 Chat，用于重试拼接及本地分词。冻结的
`response_frame_retokenized` 仅保存得到的 token 数，随对应 Attempt 和最终 Turn 进入 Metrics。

Completions 的协议完成与可观测输出分开：合法单 choice 的 `text` 可以为空；只在非空
`text` 上建立输出样本。合法 finish、完整 `[DONE]` 及固定输出 usage 校验都通过时，
零字符流式响应与零字符非流式响应一样成功；零输出事件不生成首末输出时钟，TTFT 保持
`no_output_events`，TPOT/ITL 保持 `insufficient_output_events`。usage 不用于反推帧或样本。
空 choices/usage-only 不满足已见合法 choice 的要求，缺失或非法 text 仍是协议错误；流式缺少
finish 或 `[DONE]` 仍不完整。纠正旧流式零字符误判会增加此类新请求的成功人口，不回填旧失败。

Rerank 接受两种原生非流式 JSON 结构：vLLM/Cohere 对象的
`results: [{index, relevance_score}]`，以及 SGLang 的 `[{index, score}]` 数组。
两者共用预期 top_n 数量、唯一且在原文档范围内的 index、有限且非递增的分数校验，
客户端不重排或补结果。每条结果和对象中的非 null usage 必须是 JSON 对象；元数据允许存在，
重复协议字段、混用两种分数字段或位置数组均拒绝。仅对象结构里显式报告的非负 usage
参与 token 事实；SGLang 数组没有 usage，保持 `usage_not_reported`，不填零。
这些响应是 `non_text`，不产生文字字符、输出事件或首末输出时钟。

### Rust HTTP 执行

可选的响应检查见 [独立响应检查](response-quality.md)。`ExecutorContext.quality_capture`
默认为空；开启时注入 `QualityCapture` 窄接口与共享原生预算，协议只提取回答。
终态桥接移交独立 `QualityBody` 句柄，领域事实和 live continuation 不拥有这个缓冲。
接收/结果路径不得读取完整正文、编码 IPC、写盘或等待检查；专用发送线程最多分块读取 64 KiB。
过载只产生质量错误，正式结果 writer 错误仍是 Run 故障；关闭路径不创建质量资源。
此子进程只负责可选检查，HTTP Executor 本身继续在进程内执行。

五个 HTTP 协议的 Python Plugin 继承 `HttpRequestPlugin`，构造 `HttpRequestSpec`，返回
`RustHttpExecutorRuntime`。五个 Rust 协议库各自提供 Decoder；一个显式组装 crate 生成
`perf_benchmark._native` 扩展。公共 `runtime/http/rusthttp` 拥有 PyO3 桥接、连接、计时和任务生命周期，全部计入核心。
Python 不提供 HTTP/SSE 执行后端，也不启动 Executor 子进程。

Responses 终态由 Executor 判断：`completed` 成功；`incomplete` 只有在 `incomplete_details.reason=max_output_tokens`
且 `error` 字段明确为 null 时作为预算终态成功，与 Chat 的 length 终态一致。vLLM 会把同一预算对象包在
`response.completed` 里，嵌套 `status=incomplete`、`reason=max_output_tokens`，并缺席 `error`。只有这一包装按预算终态成功；
缺席 `error` 仍记为未报告，显式 null 仍记为 False。对齐的 `response.incomplete` 缺席 `error` 时仍是 `ResponseIncomplete`。
其余 incomplete 记录 `ResponseIncomplete`/service；`failed` 或非 null error 记录 `ResponseFailed`/service，均不可重试。
没有终态的 EOF 仍是 `IncompleteResponse`/protocol，其余事件与 status 矛盾仍是 `ProtocolError`。
矛盾事件只补齐已通过类型校验的非负 usage 和既有终态标量，不吸收完整输出快照、不产生输出事件或放宽成功条件。
`finish_reason` 仅保存原生 status；三个 request 标量 `incomplete_reason`、`response_error`、`response_error_code`
经过 NativeResult、冻结 Attempt/Turn facts 和既有 request extension 保存。response_error 的 None/False/True 分别表示未报告、明确 null、非 null。
错误仅保留不超过128字节、由 ASCII 字母数字、下划线、连字符、点或冒号组成的结构化 code，不保留 message 或正文。
预算终态保留 raw clocks 和 reasoning usage 并进入成功统计人口；非文本的 TPOT/prefill/decode 仍遵守 non_text_output。

`HttpRequestSpec.build_body` 是异步 callable，由协议实现选择准备方式。数据集准备记录 snapshot
的顶层字段，随选中数据和 BlobStore 一起进入准备缓存。Hook 结束后，Executor 创建时使用这些键检查
参数冲突，并一次编码 Trial 的共用 JSON 字段。正式请求复用编码片段，编码仍需按请求生成的字段，
再与只读 mmap 正文拼接。普通 snapshot 的冲突检查无需再次读取正文。独立预热输入及 Qwen 模板
改写在各自的正文准备路径处理，live/recorded 继续按上下文组装。
公共 RequestRuntime 继续拥有 prepare task、取消屏蔽、正文接管与 exactly-once 释放。

`openai-chat` 的 `system_prompt` / `system_prompt_file` 在结构化 `recorded` / `live` 正文里合并为一条 system message，并出现在实际请求体中。任意 `context_mode=snapshot` 的原样正文在 load 阶段（`run.start` 之前）拒绝该配置，避免静默丢弃后仍把 prefix-cache / TTFT 记到服务端没看到的 prompt 上。对齐 AIPerf [#1328](https://github.com/ai-dynamo/aiperf/pull/1328) `3fc7d4c542`，该行为不在 PyPI `aiperf==0.13.0`。`openai-responses` 没有结构化合并，标为 N/A。详见 [raw payload 与 system prompt](aiperf-raw-payload-system-prompt.md)。不改 Observation，也不改 TTFT / ITL / TPOT / E2E 公式。

`openai-chat` 的 `qwen_mid_system` 默认 `off`。设为 `render_in_place` 时，仅对含非首条 `system` 的请求附上 Qwen3.5-4B 模板的原地渲染版本，不改写 message、tool 或 tool result。详见 [Qwen 中途 system](qwen-mid-system.md)。

输出 samples 由原生 `OutputSamples` 持有连续存储，以只读序列交给 Metrics；索引/切片按需构造
Python tuple，不先为整个响应构造嵌套 Python list。最后一个持有者释放时回收原生存储。
同时导出只读连续 byte buffer，每行是本机字节序的三个 i64（24 bytes）：
`received_ns`、`delta_chars`、`output_components`。事件序号是数组下标。memoryview
持有原生 owner，释放 view 后才允许回收；索引仍返回三元组。诊断 IPC 从该缓冲复制 bytes，
接收端恢复原生 owner，避免 Python 嵌套行对象；不宣称跨进程零拷贝。


PyO3 暴露同步 submit/cancel、PreparedBody，以及每个 Attempt 独立的 started/result/settled
异步通知。实际 HTTP 任务在进程内专用 Tokio 运行时执行，每个 Trial 独立持有任务和连接池。
`settled` 等待通知按需创建：原生清理完成和等待注册在同一互斥状态下串行化；
没有等待者时只更新完成状态，有等待者才向提交时的 event loop 发完成通知。
迟到的等待立即完成；该标志只在所有正文 owner 释放后更新，不提前释放正文或改变测量时间。
Python 结果转换、通知和正文导出释放使用 PyO3 桥接运行时，避免这些任务等待 GIL 时阻塞
HTTP socket 读取和计时。两个运行时跨 Trial 复用；不增加结果进程或事实队列。
submit 直接启动 HTTP 任务；桥接任务等待其完成与正文引用释放，再发出 settled 通知。
协议结果冻结后立即通过该 Attempt 的 result 通知交付；started 在请求开始时单独通知。
Python 等待被取消不会取消结果通知本身；取消 handle 后只等待该 Attempt 的资源释放。
成功请求的连接清理和 buffer lease 释放在结果交付后继续进行，settled 通知资源可回收。
工具故障在异常离开 `execute_attempt` 前汇合该 Attempt 的 settled；调用方看到失败时，该任务已离开 `active_count`。
Session 关闭启动后台清理，Trial 关闭汇合所有 HTTP 任务、正文导出和 Python 清理任务。
终态一次性转换为 Python `NativeResult` 值对象；转换或清理失败属于工具故障，停止 Run
并保留已提交结果。

正文通过 PyO3 buffer protocol 和 Bytes::from_owner 持有，不拼接、不做跨语言正文复制。
仅允许不可变 bytes 或来自 sealed BlobStore 的只读连续 mmap 分段；只读 memoryview 包装 bytearray
仍被拒绝。HTTP 按不超过 64 KiB 的共享切片发送。导出缓冲存活至网络层释放最后一个引用，
之后才能释放 Python memoryview。无共享内存 IPC，不承诺 TLS 或内核发送零拷贝。

HTTP 使用 Hyper 和显式连接任务；传输/协议/工具失败、取消或清理超限时 abort 并等待连接任务退出，
避免未完成上传继续持有 mmap。一次连接租约属于一个 Attempt，HTTP/2 通过 TLS ALPN 协商，
同一连接不隐式承载其他并发 Attempt；并发使用 Trial 池内的多条连接。
可捕获的 Rust task panic 或桥接失败属于工具故障，停止 Run 并保留已提交结果。
进程级 abort 无法保证收尾，不再提供 Worker 故障隔离。

源码安装由 maturin 在仓库根目录构建 release 扩展；sdist 包含完整 workspace、
Cargo.lock 和固定 toolchain，以及共享总首页的固定 wheel 构建输入；见[总首页打包](benchmark-hub.md)。不发布公共 PyPI 包或 deb。Trial prepare
只创建执行资源和验证时钟，不编译或下载。
时钟仍通过 nix（macOS/Linux）与 windows-sys（Windows）访问同源计数器，三次直接调用检查
Rust 时间是否落在 Python perf_counter_ns 的前后区间，不做偏移校准。
CI 覆盖 Linux x86_64/aarch64、macOS x86_64/arm64、Windows x86_64 及 CPython 3.11–3.14 常规构建；
未执行的原生平台验证必须单独声明，配置 CI 不等于已验收。

`openai-chat` Executor settings 使用 `connection_scope` 控制连接生命周期：
- `session`（默认）：每个 Session 独立连接池，同一目标最多一条连接，串行 Turn 与重试复用；
  Session 结束后由 Engine 的 `close_session` 启动后台清理，Trial `close` 汇合连接任务；不跨 Session 复用。
- `request`：每个 Attempt 新建连接，请求结束即关闭；Turn 重试同样使用新连接。
  此模式禁用 HTTP/2，确保没有多路复用改变短连接语义。
- `trial`：整个 Trial 共享连接池，可跨 Session 复用，Trial 收尾时释放。

`base_url` 必须使用 `http://` 或 `https://`，传输由 URL 自动选择。`verify_ssl` 默认为 `false`，
HTTPS 跳过证书链及主机名校验，并且不要求证书能通过 webpki 的 v3 终端实体解析，
因此平台 `openssl req -x509` 在未配置 `x509_extensions` 时生成的 X.509 v1 自签名证书可以完成握手；
设置为 `true` 使用系统信任链校验。以上均为 Executor 配置，
不作为模型请求参数。实现使用 Hyper 连接租约与 rustls TLS，使用系统根证书。
长连接是复用策略，服务端关闭、传输失败或响应清理超限后，下次请求会重新建连。
连接池创建在请求开始打点前；实际 TCP/TLS 建连在请求计时内，指标公式不变。

成功请求先冻结协议完成状态和原始接收时间戳并独立交付结果，再在后台读完 HTTP 响应体，使连接可复用。
允许长连接复用的连接域中，HTTP 4xx/5xx 服务错误也使用同一清理路径：仍保存失败状态、错误来源、
HTTP 状态和原有时间戳，完整读完消息体才允许复用。HTTP 错误状态本身不等于连接已失效，
遵循 [RFC 9112 §9.3](https://www.rfc-editor.org/rfc/rfc9112.html#section-9.3) 的消息体完整性要求。
`[DONE]` 与 HTTP EOF 可以分开发送；EOF 清理不产生响应 samples，也不进入 TTFT / E2E。
正常 Session 收尾保留已产生结果的 `trial` 域请求的后台清理，让清理完毕的连接归还共享池，并汇合任务的 settled；
仍在执行的请求和 `session` / `request` 域请求照常取消清理。显式 Attempt 取消、Trial 关闭及工具故障
仍会中断清理并释放资源。Python Session 收尾继续后台执行，不增加 Scheduler 的串行等待。
清理最多读取 64 KiB、等待 100 ms，同时受请求 deadline 和父级取消约束；清理取消不改写已冻结事实。
传输/协议/工具/场景失败、取消，以及 `request` 域的服务错误直接关闭响应体。
错误响应体不完整或达到清理上限时关闭连接，不等待服务端结束 HTTP 消息，也不改写已冻结的失败事实。

### Scheduler

```python
class SchedulerPlugin:
    async def schedule(self, trials: TrialHost, ctx: SchedulerContext) -> None: ...
```

Scheduler 用冻结 `TrialPlan` 和 `TurnStrategy` 调用 `trials.open(plan, strategy)`。`TrialPlan` 显式
保存 `StopPlan`、`ResourceLimits`、`LoadProfile`、可选 `ComparisonPoint`、`RepetitionPlan`、request
parameters 和 metadata。`trial.before_start` 只能生成允许修改 name、metadata 和 request parameters
的 `EffectiveTrial`；ID、stop、load profile、resource limits 和 comparison 保持不变。

`TurnStrategy` 通过 `TurnControl.send/retry/cancel` 和 `next_turn` 决策，不访问 Executor runtime、
Metrics collector 或 Saver。`contracts.scheduler` 声明 `SessionAdmission`、`AttemptGate` 和
`TurnStrategy`；公共 `pipeline.scheduling` 提供绝对单调时间 `RateClock`、ready/pending queue、
gate、worker、retry、stop/drain 和 `TrialSchedulingFact` 收集。四个普通 Scheduler 共享
`load: {ramp_up_s, hold_s}`，与 stop 互斥；目标值沿用各模式的并发/到达率。
冻结 RampHoldPlan 写入 LoadProfile，并派生总 duration。闭环逐步增加 Semaphore 许可，
开环用统一积分强度曲线；hold 按计划时间进入，负载是否实现另行判定。
调度起点 LoadStartedFact 经 Metrics → Saver 可靠持久化，收尾核对同源时钟。
占用窗口仍由 metrics.steady 独立控制，详见 [爬坡与保持](steady-state-pressure.md)。

Trial 结束时 Host 生成 `TrialFact`：

- `LoadProfile`：mode、目标 concurrency/session rate/request rate 和 active 上限；
- `ResourceLimits`：ready、pending sessions、pending requests；
- `ComparisonPoint` / `RepetitionPlan`：通用比较轴及重复实验身份；
- `TrialSchedulingFact`：offered/admitted/completed、drain、demand exhaustion 和终止原因。

Metrics、Saver、Exporter 只读这些 typed facts，不读取 Scheduler Plugin settings 或解析 Trial 参数键。

#### AgentX 整图重放与阶段交接

`agentx-replay` 的 `LoadProfile.max_active_graphs` 按整棵因果树计数，
`max_concurrency` 仍限制 HTTP 请求；整图各分支结束后才补下一棵树。公共
`pipeline.scheduling.causal` 负责依赖等待、事件发布与分支清理，`sticky` 负责路由身份，
有限源 `trace-causal` 复用相同机制。正常 `duration_elapsed` / `load_duration_elapsed`
停止后续 Turn 不把已完成的 Session 改为取消；未发送 Turn 保持 pending。

可选的冻结 `TrialPlan.graph_replay: GraphReplayPlan` 保存起始比例范围。公共准备层从
不可变 plans 构造 t* 快照，保留活跃链 primer、待恢复链、JOIN 和尚未启动分支；
每个 replay 重映射图、节点、分支和依赖身份，并保留源身份。正文继续复用只读 BlobStore。
首次 lanes 按快照初始化，后续补位从完整源树开头执行。此抽样执行不能替代有限源全量覆盖检查。

具体 Scheduler 管理全局 primer 对齐时钟、每 lane 额外预热配额和交接屏障。
primer 使用原请求输出预算，额外预热使用一个输出 token；所有已派发预热完成后开始正式计时。
交接沿用同一 Executor runtime、图身份与所选缓存隔离作用域，恢复时间按共同的源时间轴计算，
不把不同链的下一请求都重置为零延迟。预热失败或超时使本次执行失败。
Executor 的 `cache_isolation` 取 `none`、`salt` 或 `first_turn_prefix`；后两者在同一重放树的
所有分支及 warmup/profiling 中共享，新树重放和 Trial 更换。salt 作为顶层后端字段发送；
marker 在每次完整请求的首条有效 user 内容或 completions prompt 前幂等插入，限 Chat、
Responses、Completions。两者的发送事实均不能证明真实后端缓存效果。

`AttemptPlan.phase` 明确为 `warmup` 或 `profiling`（默认）；可选 `output_tokens`
仅用于 warmup 的发送预算。Engine 保存实际预算及 `RequestMeasurements.phase`，
Attempt / Turn / SQLite / ResultReader 保留该事实，原始 reference 输出长度不改写。
`AgentXReplayFact` 记录正式起止时间、计划时长、预热完成情况、缓存验证状态和图计数；
不增加领域层级，也不让 Scheduler 访问 Metrics 内部状态。

Standard Metrics 的独立 `agentx_profiling` 窗口仅选择明确分配到 profiling 的请求，包含 drain；
预热请求仍可靠保存并保留在原有通用统计中。AgentX 派生公式使用独立名称和版本，
不改变通用 ITL/TPOT/吞吐定义。未验证的场景锁、协议输出资格、context overflow 和缓存隔离
保持 unknown，不能据普通运行成功宣布官方可提交。当前 SQLite schema 为 24，旧版本直接拒绝。

#### 全局概率重发与取消

`turn-closed-loop` / `turn-open-loop` 调度独立 Turn，严格要求每个 Session 一个 Turn，不自动拆平多轮会话。
`session-closed-loop` / `session-open-loop` 调度完整 Session，接受任意非空 Session，包括单轮会话。
同一 Session 的 Turn 仍严格串行，不要求不同 Session 的轮数相同；名称不改变 `Run -> Trial -> Session -> Turn` 层级。

四个 Scheduler Plugin 共用全局 `settings.retry` / `settings.cancel`，不解析数据集场景字段、
不注入 HTTP header，也不通过 Hook 改变请求控制。两者独立选择 `model`，当前只接受
`constant`：每次以固定概率独立抽样，不保证有限样本的精确比例。实现复用 Python 标准库
`random.Random`，采用与 [k6 seeded randomness](https://grafana.com/docs/k6/latest/javascript-api/k6/)
相同的可复现随机抽样思路；不新增分布注册框架或依赖。

```yaml
seed: 42
pipeline:
  scheduler:
    plugin: turn-closed-loop
    settings:
      max_concurrency: 10
      retry:
        model: constant
        probability: 0.3
        on_status: [succeeded, failed]
        max_attempts: 3
        delay_s: 0.5
      cancel:
        model: constant
        probability: 0.1
        after_outputs: {min: 3, max: 20}
```

- `retry.on_status` 默认 `[failed]`，只接受 `succeeded` 和 `failed`，不重复、不为空。
  每个符合条件的 Attempt 结束后独立抽样；失败还须 `retryable`、`recoverable`，成功须
  `recoverable`，且都不能有 fatal error。取消不重发。`max_attempts` 包含首次请求，
  默认 1；`delay_s` 是非负固定间隔，默认 0.2 秒。概率默认 1，省略整个 retry 时不重发。
- 成功后重发是同一个 Turn 的新 Attempt，使用进入该 Turn 前的上下文，不把前一次输出
  加入本次输入。所有 Attempt 按实际状态独立保存；最终 Attempt 决定 Turn 状态、主指标
  和后续 live 上下文。前一次成功、最后一次失败时，Turn 仍为失败，不用成功响应覆盖失败。
  重发仍经过原有 delay、request rate、prepare、concurrency admission 与 stop/deadline。
- `cancel` 省略时不启用概率取消。配置后必须选择一个触发条件：`after_outputs` 为正整数，
  或 `{min: 正整数, max: 正整数}` 的均匀整数范围（包含上下界）；也可使用非负
  `after_first_output_ms`，从首个输出开始计时。两种触发条件互斥。
  每个 Attempt 开始前抽样是否取消，选中后才生成阈值，收流期间不再抽样。
  输出事件不等同于 token 或网络 chunk；未达到阈值就结束的请求保留实际结果，因此实际
  取消率可能低于配置概率。一直没有首个输出时，首输出定时器不启动。
- 两个 policy 的 `model` 默认 `constant`，probability 必须是有限的
  `[0, 1]` 数值（拒绝 bool）。概率 0 表示从不选中，1 表示每次选中。
  全部调度随机性统一使用配置顶层 `seed`，默认 0，必须是整数且拒绝 bool。
  所有 Stage settings（包括 Scheduler、retry、cancel）内禁止配置 seed；开环到达、重发、取消及阈值抽样均从这个全局 seed 派生。
  未知模型、未知字段、非法概率和范围都在 Stage 配置冻结前拒绝。
- 抽样由全局 seed、运行时 Session ordinal、Turn ordinal、Attempt 编号及决策类型
  决定，不使用并发完成顺序、新生成的 Run/Trial ID 或数据集 metadata。
  retry、cancel、取消阈值使用独立随机序列，调整其中一个策略不会扰动另外两个。
  相同输入顺序在 comparison/repetition 中复用相同抽样；cycle 中每次重放的 Session ordinal
  不同，因此独立抽样。更换 seed 可换样。自定义执行入口须提供稳定且唯一的 Session ordinal。
  `TurnControl.session_ordinal` 只读暴露该序号，`plan_attempt` 显式接收该序号，不读取 Engine 内部。
- `control` 仍用于明确的 Attempt 场景断言或故障注入；它的输出触发条件不能与 `cancel`
  同时配置。`control.expected_status` 是每次 Attempt 的断言，不能把概率取消理解为必然
  取消；不满足断言时保留实际请求状态并标记场景失败。取消后是否继续下一 Turn、是否保留
  部分 live 响应，仍由 `continue_on_cancel` / `retain_partial` 决定，两者默认 false。

仅测试超时重试时，在 Executor 设置 `timeout_seconds`，并使用
`retry: {model: constant, on_status: [failed], probability: 1, max_attempts: 3}`。
这会覆盖所有可安全重试的失败，不只超时。超时是客户端观测到的失败，不意味着服务端未执行。

### Metrics

```python
class MetricsPlugin:
    def create_backend(self, *, seed: int) -> MetricsBackend: ...
```

解析设置已在 Plugin 构造时注入。Backend 同步实现 `open`、`consume(facts)`、
`finalize_trial(TrialFact)`、`release_trial`、`finalize_run` 和 `close`。它只消费冻结的
`MeasurementFact` / `TrialFact`，返回按 identity 关联的 `MetricUpdate`、`TrialMetricReport` 和
`MetricPoint`。

公共 `MetricsRuntime` 独占容量 8,192 的记录队列、单 owner thread、每批最多 100 条、首条后最多
等待 100 ms、identity 完整性校验、`ComputedResultBatch` 组装、结果发布和故障传播。Backend 不接收
可变 Domain 对象，也不控制队列或发布。
`ComputedResultBatch` 直接沿用 MeasurementFact 中已冻结的 metadata、usage 和 plan，不先解冻再复制；
Backend 通过公开的 `ScalarMetricRecord` 构造指标值；Host 校验类型并隔离指标集合，
直接复用这些值，同时生成不可变 measurements。`ScalarMetricRecord` 构造时
校验文本、有限标量、字段限制并复制冻结 statistics；固定描述的校验缓存最多 256 项，不随事实数增长。
批次直接包含 `TurnResultRecord`、`SessionResultRecord`、`AttemptResultRecord`。Saver 复用同一记录，
不恢复可变领域对象，也不对已冻结请求结果再次 snapshot。Run/Trial/Session 启动态仍由 Saver Host 冻结。

Standard Metrics 在同一个 owner thread 中复用正式原始输出事件间隔，为每个最终 Turn 保存
`itl` 的 `am`（ms，`protocol_output_event`）。它只增加单请求均值，Trial/Run 分布仍使用全部
原始间隔，不对各 Turn 均值再平均。失败/取消 Turn 可以保留已观测部分的 ITL 均值，但不改变
成功请求聚合的资格。非流式、非文本、输出不足或样本缺失保留不可用原因；不从 Trace 补造。

余量等待通过 `wait_for_results` 检查下游 Saver，再检查 Metrics。Session 启动及请求准入等待可取消，
不在 HTTP 收流路径等待写库。两个 writer 各自单线程拥有 backend；容量计入排队与正在处理的记录。
完成、故障或关闭通过事件唤醒等待者，唤醒后复查原来的四分之一容量阈值。
`flush()` 控制命令结束当前部分批次并等待此前处理与发布完成；Saver flush 确认提交。
取消等待不取消已开始的写库；过载仍使 Run 失败，保留已提交的部分结果。

### Saver

```python
class SaverPlugin:
    def open_reader(self, location: str) -> ResultReader: ...
    def create_backend(
        self, run: RunRecord, ctx: SaverContext
    ) -> SaverBackend: ...
```

Backend 只同步实现 `artifact`、`open`、`write_batch(Sequence[ResultRecord])`、`finalize(RunRecord)` 和
`close`。输入是 immutable snapshot records；`finalize` 返回 `ResultReader`，不关闭 backend。
在 `close` 前仍接受低频 Run measurements（例如 Saver/Exporter 自身的终态耗时）；
Host 在关闭前确认这些补记提交，不重新执行 Exporter。
Coordinator 将最终 Saver 关闭和 Run 终态事件置于部分结果恢复范围之外：关闭开始后，
取消或交付失败不得重新 finalize、补写已关闭 writer，或改写已提交的 Run 状态与结束时间。
已有 benchmark cancellation token 时，最终交付继续等待清理完成并保留该取消结果；
仅外层任务取消时，先完成已取得资源的关闭，再向调用方传播 `CancelledError`。
关闭前的 Exporter 失败仍更新失败 Run 并保留请求事实；关闭/封存失败传播原错误。
`ResultRecord` 在 `contracts/results.py` 定义并由公共目录导出，包含 Run、Trial、TrialFact、Session、
Turn、Attempt、Measurement、MetricWindow 和 MetricPoint。`read_updates()` 复用这些记录，
`ResultUpdate` 显式携带 `revision/entity_kind/internal_record_id/key/record/run_id/trial_id`，不暴露 SQLite 表名和行字典。
请求结果中的 measurements 是冻结映射，scalar metrics 是已验证的冻结 dataclass；读取变更时也恢复同一类型。
SQLite 仅在落库边界对嵌套字段编码 JSON；动态字段校验原值，已验证 `ScalarMetricRecord` 不重复遍历，
再由 orjson 按需适配当前不可变容器，
不预先复制整棵 dict/list 树。保留字符串长度、有限数值、字段/凭据限制和 JSON key 排序；
排序保证重复终态记录的字节级冲突检查稳定。

schema 22 使用类型化 `request_facts`、公共画像/计划/错误字典及指标定义表，`quality_samples` 按 `request_id` 保存导入的样本分数。
字典哈希仅定位候选，完整规范内容比较才建立共享；缓存同时限制条目数和字节数。
Attempt 保存自身指标，Turn 保存相对已关联最终 Attempt 的新增/修改/缺失项。
共享的指标集合定义包含每个指标的名称、单位、来源、公式版本、统计字段结构和可用性/原因；数值不重算。
全 null 统计值省去重复 null 数组，由已保存的统计字段结构恢复；缺失与显式 null 不混淆。
公开结果逐值恢复；没有旧格式解码、兼容入口或 migration。
`iter_turn_records` / `iter_attempt_records` 每次有界取行；`iter_summary_records` 只读取低频正式结果。
需要用户分页下钻时使用 `request_page`，不要将迭代器转为整个 Run 的列表。

新 SQLite 结果使用 8 KiB 页面，在创建 schema/WAL 之前设置，改善固定事实记录的页面填充率。
自动 checkpoint 使用 500 页，保持约 4 MiB 的原字节预算；不并发创建多个 writer，也不重建已有结果文件。

公共 `SaverRuntime` 独占 snapshot、容量 8,192 的记录队列、每批最多 100 条、单 writer thread、
事务/flush/finalize/close、过载失败和 partial results。SQLite Backend 不接收可变 Run/Trial/Session/
Turn，也不重新实现后台队列。当前 artifact 是 schema 24，measurement contract 是
`standard-window-v14`；旧 schema/contract（包括 v13）立即拒绝，不执行 migration。v14 将合法 choice/text、finish、完整 DONE 和固定 usage 都通过的零输出 Completions 流纳入成功人口，不生成输出事件或首末输出时钟；缺终态仍失败。v13 的预算终态成功人口和空成功人口 token 均值的 unavailable/no_samples 保留，
三个终态标量复用既有 extension_json，不增加物理列。v12 的冻结负载计划、可靠调度起点、精确 hold 窗口和客户端流量/输出边界占用及既有传输延迟公式不变。窗口和不可用语义见
[sweep SLO](sweep-slo.md)。v9 增加
Effective/Active 时间加权吞吐和 `effective_latency`。v10 不改这些代数，也不改
v8 的 TTFT、ITL、TPOT、E2E 单位和分母；它把输出事件收成共用组件掩码。
口径见 [服务压测指标对照](serving-benchmark-metrics.md)。
SQLite Backend 的 close 先关闭数据库，再封存最终版本，涵盖 Exporter 最终 Stage 状态。
本机有其他 writer 时持久登记待封存位置；最后一个 writer 关闭后串行处理，封存期间新 writer 等待，避免压缩与请求测量同时运行。
同源 Parquet archive version 1：summary 独立永久，details 与 SQLite 共用结束后七天期限；
格式校验、读取边界、延期清理和命令见 [分层结果存储](tiered-result-storage-design-2026-09-30.md)。

### Exporter

```python
class ExporterPlugin:
    async def export(
        self, run_id: str, results: ResultReader, ctx: ExporterContext
    ) -> ExportResult: ...
```

Exporter 只通过 `ResultReader` 的通用 Run、Trial、Metric 和 Comparison 视图读取已提交结果。
`comparison_points(run_id)` 返回通用轴定义；没有 sweep 或 `max_concurrency` 专用查询。Exporter 可以
优化标准指标展示，但未知指标必须有通用路径。

Plugin 返回 `ExportResult(outputs=...)`。Host 始终先执行 console，再按列表顺序执行附加
Exporter；任一导出失败使 Exporter Stage 和 Run 失败。Host 校验结果、把每个
`ExportOutput` 登记为 Run artifact，并发送固定 lifecycle event；Plugin 不伪造 Stage 终态事件，
也不读取可变 Run metrics。

`telemetry` 附加导出器把已提交结果挂成 JSON 快照。挂载点是
`pipeline.exporter.plugins` 中的 `plugin: telemetry`，产物 kind 为 `telemetry`。
形状是 `TelemetryExport = {mount, run: {run_id, name, status, trial_count, session_count, turn_count}, trials: [{trial_id, name, ordinal, status, comparison, window: "overall", metrics}]}`。
每个 metric 沿用 ResultReader overall 窗口的 unit、formula_version、availability、
unavailable_reason、source、statistics 和 statistic_metadata。示例与字段表见
`examples/telemetry/README.md`。

## Hook 与生命周期边界

Stage Host 发送 `started/completed/failed/cancelled`，Plugin 不能发送或改写 Stage 终态。仅
`run.before_start` 和 `trial.before_start` 可 inline 拦截：前者只改 name/metadata，后者只改
name/metadata/request parameters。工作台已登记的任务名须与正式 Run 一致，若 Hook 为该任务返回了不同名称，启动即失败。
其他 Hook 后台观察冻结 snapshot；失败只记日志和计数。
单次后台调用的等待上限是 `hooks.timeout_seconds`（默认 30 秒，有限数 >0）；绑定上的
`timeout_seconds` 覆盖该值。超时取消这次调用，记一次 handler 失败（错误含 TimeoutError 和
Hook 名），不单独计数，worker 继续处理后续事件。worker 被取消时，未超时的 Hook 仍会跑完；
`close()` 和已退出 worker 的剩余队列同样受这个上限约束。单个 worker 上 `close()` 的最坏等待约为 队列长度 × (`timeout_seconds` + 宽限期)。`close()` 逐个 drain 已退出的 worker，多个 worker 的等待会累加。Hook 若吞掉取消并继续运行，该次收尾再等这 1 秒后放弃等待，仍只记一次失败，worker 和 `close()` 继续。被放弃的调用会在后台继续运行，可能与同一 Hook 实例处理的下一个事件重叠；Hook 若持有共享状态需自行加锁。放弃的任务保留引用，避免事件循环关闭时报告 pending 任务，也不挡住循环关闭。调用方若在宽限内被取消，宽限结束后取消会重新生效。inline 拦截不使用该超时。

Hook 不控制 admission、retry、取消、持久化或指标公式。高频观察事件可以按 Hook 队列策略丢弃，
核心 `MeasurementFact`、Metrics/Saver 队列记录和已接纳的部分结果不可丢失。队列过载或 writer
故障必须使 Run 失败，并保留已经提交的结果。

`lifecycle` 是后台观察 Hook。挂载点是 `hooks.events.run.completed` 中的 `hook: lifecycle`。
Host 发出 `run.completed` 后，dispatcher 交付冻结 snapshot。Hook 把它投影成
`LifecycleNote = {mount: "hooks.lifecycle", event: "run.completed", run_id, stage, at, at_ns, status}`，
只复制 `data.status`。它不发送 Stage 终态，不改 name、metadata 或 request_parameters，
不读 ResultReader，也不写 SQLite。输出只能原子新建，已有文件或符号链接一律保留并记录后台
Hook 失败；重复运行需使用尚不存在的输出路径。示例与字段见 `examples/hooks/README.md`。

## Observation 扩展

正式类型从 `perf_benchmark.pipeline.contracts` 导出：ObservationSettings、TraceContext、ClockAnchor、
ResultUpdateCursor、ResultUpdate、ResultUpdatePage、ResultCommit、SampledOutputTrace。公共目录是唯一显式导出清单，内部 Host 不保留另一套兼容导出。
请求 Trace 默认使用 `observation.trace_mode=benchmark`。`observe`/`debug` 时，HTTP Executor 复用公共 Trace Header 注入；`validate_observation()` 启动时校验本实现静态 Header 冲突，
非 HTTP 实现可以保留默认验证。开启 Trace 时 AttemptInput 交接冻结 TraceContext；Engine 独占 result_ready_ns。
关闭 Trace 不影响 Observation 时钟锚点、基础采集和 SQLite 请求事实。
Saver Plugin 提供 `open_reader(location)`，自动 Observer 使用同一 catalog 绑定实现后打开只读 Reader；
仓内新 Saver 的读取实现仍留在自身目录，Observation 不识别私有存储字段或自行选择备选实现。
只读查询应用使用通用 `run_record`、`measurements`、`request_page` 契约，后者返回 `RecordPage`（items/total），提供稳定排序和区间交集筛选；接口、分页和部署见 [Run 统一观测](run-observation.md)。
增量版本、短事务、指标来源、单进程所有权和失败语义见 [Observation 契约](observation.md)。

## Conformance 验收

新增实现至少证明：

- 只依赖 `perf_benchmark.pipeline.contracts`、所属 Stage Context 和明确公开的 support；
- parser 拒绝未知字段，factory 实际收到解析且冻结的 settings；
- 使用本 Stage 的 mock 输入可独立通过，不依赖相邻具体 Plugin；
- 取消、异常和正常路径的资源均只关闭一次；
- core/pipeline/runtime 不导入具体 Plugin，具体 Plugin 不跨目录导入另一实现；
- 替换该实现时 Pipeline 不识别插件名或私有配置键；
- 修改测量或持久化语义时同步更新 contract、runtime、Metrics、schema/reader 和行为测试。


### 公共调度机制与观察诊断

使用 `SchedulerBase` 的 Plugin 必须实现 `create_strategy(plan, started_ns)`，由 Plugin 选择和构造策略。
`StandardTurnStrategy` 要求显式传入 `reuse_session_arrival`；单轮 open-loop 选择 True，其他内置模型
选择 False。公共机制不根据 `LoadProfile.mode` 字符串选择策略，mode 只描述负载事实。
`run_workload` 每个 Trial 只监视一次取消和 Attempt 过载；策略直接等待到达时钟。
停止提供 Session 后，监视任务不再中断 stop 投递，Host 等待已接纳任务完成并释放监视任务。
独立 Scheduler 仍可直接实现 `schedule()`，复用公开的 rate clock、admission、gate 和 worker。

Metrics/Saver Host 的 `enable_diagnostics()` 返回 `DiagnosticSource`，调用后获得冻结的
`WriterSnapshot(queued, processing, processed, batch_seconds)`。Observation 只消费这个只读回调；
队列、writer 和提交能力保留在所属 Host。快照是低频诊断采样，不用于公式或调度决策，多个计数
可能跨越一次 writer 状态更新，不表示事务一致的请求事实。关闭 Observation 时不启用诊断计时。
运行级观察锚点通过 `SaverRuntime.write_run_measurement()` 提交并 flush，不直接操作 writer。

全局随机种子由 Coordinator 从配置顶层 `seed` 校验并传入冻结 Context，默认 0。
SchedulerContext 和 MetricsContext 暴露该整数；MetricsRuntime 将它传入
`MetricsPlugin.create_backend(seed=...)`。标准 Metrics 的 bootstrap 使用该 seed
及 comparison point/window/metric/statistic 派生随机流，不以 Run ID 决定抽样。
TrialContext 继承相同 seed，供公共执行层进行 Trace 采样；配置不注入 Plugin settings。
离线生成入口采用相同的顶层字段、默认值和校验规则。

## Sweep 与 SLO 结果反馈

四个 Scheduler 共用 `pipeline.sweep`。具体 Plugin 的 `trial_plan(settings)` 负责将一个扫描值
变成合法的 TrialPlan；公共层负责重复、预算、选点和比较，不访问 Executor 或 Metrics Backend。
`SchedulerPlugin.validate_metrics(metrics)` 在 Run、日志和外部资源创建前调用；Metrics Plugin 的
`describe()` 返回冻结 `MetricsCapabilities`（指标名、正式单位、统计量及窗口），以便校验 SLO。
`turn-open-loop` 与 `session-open-loop` 的 `request_rate` 自适应搜索在公共 settings 解析中要求完整的
`sweep.validity` 三项条件，缺失时在创建 Run 资源前失败；不补隐式阈值。

`TrialExecution.outcome` 在退出 `TrialHost.open()`、完成 Metrics finalize 与 Saver flush 后返回
冻结 `TrialOutcome`；提前访问报错。它携带 Trial 身份、终态、调度事实和已提交 MetricPoint。
执行或收尾错误继续抛出，不返回伪完整结果。任务超时取消持久化取消的 Trial 及已执行部分结果。

`TrialHost.record_sweep(SweepRecord)` 通过公共 Saver 单 writer 写入并确认提交。schema 22 的
`sweeps` 表保存有序定义、开始、逐 Trial 证据和搜索终态；`ResultReader.sweep_records(run_id)`
以及 `read_updates()` 返回冻结记录。每条 SloCheck 保存原始阈值、规范化阈值/单位、实际值、
样本数和判定原因。Trial metadata 的 `sweep_group/sweep_phase` 关联在超时前已开始的探测。
这些公开数据只描述搜索决策，不改写请求事实；Exporter 必须从 Reader 展示结论。

完整配置、停止状态和单位见 [sweep-slo.md](sweep-slo.md)。

### 请求画像与离线分组

`TurnDraft.profile/recorded_profile` 提供无正文的 `RequestProfile`；角色 token 计划与原 token 计划
由 Host 一次批量解析。`TurnRequestFacts.profile` 表示实际发送事实，Engine 将其关联到每次 Attempt。
live continuation 是 Session 私有的 `Continuation(payload, profile)`，不持久化 payload。
`TrialMetricReport.groups` 返回通用 `GroupedMetricRecord`，公共 Host 与 MetricPoint 一起可靠写入 Saver。
`ResultReader.grouped_metrics` 和 `read_updates` 是报告读取边界。详见 [请求分析](request-analysis.md)。

## 准备后的生产 Trace 扩展

生产来源的 tokenizer 加载和正文生成在 corpus 离线命令完成；各来源 Normalization 只校验
准备产物并将其映射为 TurnDraft。记录转换继续通过 Arrow batch，正文进入临时 BlobStore。
`Turn.source_created_at` 从已选择的 `created_at` 保留来源时间，供 timeline Scheduler 使用；
来源时间不替换任何实测时间戳。

`openai-completions` 使用 `HttpRequestPlugin` / `RustHttpExecutorRuntime`，输入契约是
`input_kind=completion`、`context_mode=snapshot`，正文为 `{"prompt": "文本"}`。
端点固定 `/v1/completions`，只接受单一 completion，默认以 `max_tokens` 和
`ignore_eos=true` 执行固定输出并校验实际输出 token 数。Hook 参数 `max_tokens` 接受正整数和
`null`。显式 `null` 由服务端决定预算，显式 `ignore_eos: false` 允许 EOS 提前结束，
这两种情况都不做固定 token 数校验。`fixed` 数据集要求保留原目标和固定输出。token-prefix
预热要求保留一 token 预算。冲突的 stop、echo、n、best_of 配置在执行前拒绝。
JSON/SSE 解码位于该插件的 Rust crate，公共传输继续拥有原始 bytes 时间戳、取消与清理。
usage 缺失保留未知；请求中声明固定长度不代表服务端已被验证会遵循该长度。

开环的 absolute target 不因客户端落后而重设。时钟在 Executor prepare 完成、进入实际调度时
启动；duration 不消耗在 Rust 构建和 runtime prepare 中。随机间隔不事后归一化。
Gamma 配置为 `arrival_distribution: gamma` 加正数 `gamma_shape`，小于一表示更强突发。
load 在指定 ramp_up_s 内将两个开环时钟各从零增加到其目标，随后保持 hold_s；按累计积分求绝对目标。Poisson/Gamma 间隔保留 seed 与分布语义，不在事后归一化。

`turn-open-loop` 的 `prefetch` 默认 `0`，按身份返回数据集，不在测量时钟前缓冲。
正整数 N 按 request node 缓冲，跨过 N 的 graph 整图保留；`all` / `-1` 只物化有限数据集，
无限源或 `on_exhausted: cycle` 且没有 `session_count` 的运行在迭代前拒绝；`start` 只取
启动并发，不走完无限迭代器。`sweep.kind: guidellm` 保留同步、吞吐基线和 constant/Poisson 插值序列；各步共享 load，基线吞吐从预先选定的正式 hold 或 overall 窗口读取，不回退。详见 [GuideLLM](guidellm-prefetch-rampup.md)。

## causal 与应用准备入口

`Turn.causal` 在 Normalization/Arrow/PreparedCorpus 中保存冻结 `CausalNode`、`Dependency`。
Selector 按完整根图筛选；执行前检查节点身份、根时间、引用、分支顺序、隐式串行边形成的环，
以及一条分支恰好映射一个完整 Session。trace-causal 根图原子预留全部分支额度，只有整图收尾后
释放；`reserved_sessions` 与实际 active_sessions 分别计算。单图超过 max_active_sessions 在执行前失败。
AgentX 子代理的 `branch_mode` 是 `spawn`。`parent_correlation_id` 是直接父分支的 `correlation_id`，
不能单独区分 SPAWN 与 FORK。SPAWN 用自己的 `correlation_id` 登记 sticky，不走
`register_child_routing`。FORK 共享父 entry。`join` 只表示父是否等待，不共享父 sticky。
`max_concurrency` 是 sticky worker 数。详见 [生产 Trace](production-traces.md)。

`TurnStrategy.wait_turn` 是异步资格入口，Engine 在 Session 首次实际启动以及各 Turn 生命周期与正文
准备前等待；普通非 causal 路径不调用它。`eligibility_started_ns/eligibility_finished_ns`、
`dependency_ready_ns/eligibility_target_ns` 与原请求 target/offered/admitted 时间分别保存，不进入
TTFT/TPOT/E2E。整 Session 仍由 SessionRunner.run 执行，ready window 不变。

启动边通过 `AttemptControl.started_callback` 和 Rust 可选可靠 started 帧推进。只有存在启动依赖的
前驱请求开启通知；Rust 当前 Attempt 内的单槽通道交给有界通知协程，通知先于终态帧交付。未开启
时没有额外通知协程。通知或子进程故障沿可靠执行路径使 Run 失败，不能用后台 Hook 替代。
未实际启动的前驱不能伪造启动事件；无法满足的后继保持未执行，TrialSchedulingFact.graph_coverage
保存 selected/started/completed/blocked 和原因。全局取消释放等待与整图额度。

`Coordinator.execute(..., evidence=..., preparation=...)` 仅接收无正文关联事实及窄
`TrialPreparation`。Host 在冻结 EffectiveTrial、登记 Trial 后，正式测量资源与时钟启动前调用
prepare，并提供已选 PreparedCorpus 与 Executor Plugin。PreparationFact 写入现有 Trial metadata。
应用层预检已选初始输入，查询模型，再顺序执行服务预热与可选的主动缓存预热。两类准备复用
Executor 的 prepare/execute/release 和 Session/runtime close，准备响应随准备 Session 释放。
本地预检对输入调用共享服务 runtime 的 prepare_attempt 并立即 release/close_session，
无需 execute_attempt，也无需启动 Turn、累计尝试数或保留全部准备正文。通过后重新准备并发送请求。
正式执行重放原 Session，保留原请求参数、正文与历史。正式 Attempt/Turn 与测量窗口从准备结束后开始。

服务准备要求 `cache_isolation` 为 `salt` 或 `first_turn_prefix`，使用独立缓存域。PreparationFact
按实际模式记录 `salt_sent_backend_unverified` 或 `first_turn_prefix_sent_backend_unverified`，
尝试后失败或取消记录对应的 `*_attempted_backend_unverified`，尚未尝试记录 `not_sent`。
主动缓存预热要求独占 vLLM 与 salt，使用正式 cycle 0 的域。其 `cache_warmup` 摘要记录计划、
尝试、成功、状态及客户端输入证据，随 Trial metadata 持久化。失败或取消保留已知准备事实。
Chat 的 `token_prefix` 在预检中调用远程 render 取得实际 token ID。Chat Executor 使用正式请求构造路径准备
纯文本首轮，并发给正式入口的 vLLM `/v1/chat/completions/render`。应用层按前 K 个 ID 的实际序列分组，
仅将至少两个已选 Session 共享的前缀交给预热执行。预热走 `/v1/completions` 的整数 prompt，
使用与正式 cycle 0 相同的模型及 salt，输出预算为 1 token，禁用额外 special token。
渲染属于准备阶段，render 调用与响应均排除在预热推理计数、正式请求事实和测量窗口之外。
清理错误以 cleanup_failure_reason 单独保留安全的阶段标识，不覆盖原请求失败；包装异常抑制原始
异常链，防止清理错误中的正文或凭据经日志泄漏。
正式 prefix-cache 基线在两类准备及 runtime 关闭后抓取，端点采集失败只影响观测可用性。
准备成功和观测目标覆盖均不足以确认后端命中或 rank 覆盖。

所有推理只使用 Executor settings 的 `base_url`，准备阶段没有独立 URL 覆盖接口，也不按 rank 选择端点。
Chat render 与整数 Completions 填充沿用同一服务入口、模型及 salt；协议可使用不同 API 路径。
应用不能直接改写 PreparedRequest 或借 metrics URL 进行推理路由。
缓存准备使用固定数目的 worker（至多 32）从 input → repeat 的轻量任务迭代器领取工作，
不按总请求数创建任务或正文队列。相邻输入副本连续领取，不增加每个前缀的完成屏障；有并发时
实际网络到达与完成顺序仍由运行时、网络和服务决定。
同一时刻只持有在途 worker 的请求副本。发现失败或取消立即通知分发器，在等待 release/session close 前停止新派发；
所有在途清理完成后才关闭 runtime 和临时 BlobStore。

`PreparationUsage` 仅记录服务返回的已知 input/output token 小计及各自覆盖请求数，不使用本地 tokenizer
补充服务 usage。`CacheWarmupFact` 保存计划/尝试/成功请求数与至少成功一次的 `covered_inputs`，
重复次数不放大输入覆盖。不保存 URL、Header、正文、原始前缀或实际 salt。客户端成功、实际 rank 覆盖及
KV 驻留验证分别表达。唯一推理 URL 规范化后的 SHA-256 保存为 `endpoint_fingerprint`，使服务地址变化
进入比较而不暴露原始 URL。单入口准备事实要求 artifact schema 24；旧 schema 立即拒绝，measurement
contract 与正式指标公式保持不变。
准备成本保留单调时钟结束点；Trial Host 在正式 `trial.start()` 前补充 `formal_start_delay_ms`，不会更改
TTFT/E2E 等公式。总耗时包含基线等待和其取消清理；单项未开始则保留 None。

`MetricsPlugin.compare` 是跨 Run 公式入口，输入 ResultReader 与比较规范；结果是派生报告数据，
不是第二套 Run 事实。公共 HTTP snapshot 模板只负责配置合并与 mmap 分段正文；Completions、Responses、
Embeddings、Rerank 的请求策略、响应结构和完成条件分别保留在各自 Executor。

当前 PyO3 验证见 [Executor 批量交接验证](executor-batch-validation.md)；[首次进程内迁移与旧 Worker 数据](executor-pyo3-validation.md)保留为历史对照。


### 执行对象身份

Trial、Session、Turn 构造必须显式提供 `id`，领域模型不生成默认 UUID。
Coordinator 按 Run 身份和 Trial 序号分配 Trial；PreparedCorpus 按 Trial 身份、
本次执行的 Session 序号和 Turn 序号分配子身份。回放周期继续推进执行序号，
原数据集身份保存在 source metadata。Attempt 使用 Turn 身份和 attempt number。
这些身份用于父子关联、状态更新及结果读取，不作为时间戳或指标排序依据。
Run 可默认生成一次运行身份。测试和直接使用执行契约的调用者同样必须明确身份。
