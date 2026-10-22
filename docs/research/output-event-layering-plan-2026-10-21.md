# 输出事件分层：现状、Recipe 对照、改造方案与影响

日期：2026-10-21。**仅方案分析，未修改实现、配置或测试。** 本地 HEAD 为 `1cea4aa027c41337ae825e61d5810acda818fc84`，分析包含当前未提交工作区；其中 Metrics/SQLite 正有并行修改，当前读取到的契约是 `standard-window-v10`、schema 20。实际实施前需要重新核对版本与工作区。

后续状态（2026-10-22）：本方案涉及的输出事件统一已通过 [PR #69](https://github.com/Loading-Universe/perf-benchmark/pull/69) 合入。下文是当时的方案记录，其中工作区版本号不代表最终发布契约；当前事实和版本以 [Plugin runtime](../plugin-runtime.md) 及 [结果 schema](../../perf_benchmark/plugins/saver/sqlite/schema.py) 为准。

## 1. 建议是什么

建议保留现有“公共 Rust HTTP + 协议 Decoder + Metrics”的结构，改进两个接口事实：

1. **Decoder 明确返回这帧包含什么输出**，不再用 `字符数 > 0` 和一个额外零字符标记来共同表达输出语义。
2. **采样保留输出类型，指标使用统一事件口径**，避免 Chat 与 Responses 对相同 reasoning/工具行为给出不同计时窗口或不同可用性。

推荐的采样表示可以仍是三个整数：

```text
现在：(event_index, received_ns, output_chars)
建议：(received_ns, delta_chars, output_components)

event_index = 数组位置 + 1，不再单独保存。
```

这样能保留逐事件类型，原生采样仍为 24 字节；代价是必须把“样本按接收顺序排列”写成明确契约，直接更新全部消费者。**这不意味着整体改造没有性能代价：把此前丢弃的 reasoning 事件纳入后，事件条数、Unicode 字符计数和 ITL 统计工作量都会增加。**

不建议引入 Recipe 作为运行依赖，也不建议复制其携带文本、工具对象、logprobs 的完整事件流。我们需要的是足以支持测量的紧凑语义。

## 2. 先区分四种东西

| 层次 | 是什么 | 是否等于一个 token |
| --- | --- | --- |
| 网络读取 | 客户端一次读取到的字节块 | 否。一块可能有半帧或多帧 |
| API 协议事件 | 完整 SSE data，例如正文 delta、usage、完成 | 否。事件可能只含结构信息，也可能含多个 token |
| 可观察输出事件 | 按明确规则识别出的正文、reasoning、工具输出等 | 否。它是客户端收到的输出单位 |
| 服务端 token usage | 服务报告的 prompt/completion 等计数 | 是服务报告的 token 总量，但通常不提供逐 token 接收时间 |

输出事件分层解决的是第三层的身份和统计规则。它不会凭空让客户端拥有逐 token 的真实时间线，也不能把 TTFT 解释为 GPU 首 token 完成时间。

## 3. 我们现在的完整调用链

```mermaid
flowchart TD
    A[HTTP 读取字节] --> B[立即记录应用读取时间 at]
    B --> C[SSE framing]
    C --> D[协议 Decoder.feed]
    D --> E[字符数与 done]
    D --> F[额外取零字符输出标记]
    E --> G{chars 大于 0 或零字符标记}
    F --> G
    G -->|是| H[追加 index / at / chars]
    H --> I[检查取消或故障场景触发器]
    H --> J[原生 OutputSamples]
    J --> K[AttemptResult / ResponseTrace / RequestMeasurements]
    K --> L[TurnFact / AttemptFact]
    L --> M[Metrics 计算与临时 DuckDB 聚合]
    M --> N[Saver 保存请求摘要与指标]
```

### 3.1 协议层返回值很小，但丢失了输出身份

`Decoder.feed` 返回 `(i64, bool)`：字符增量与完成标记；`take_zero_char_streamed_output()` 再补充“虽然零字符，但算输出”的状态。[当前接口](../../perf_benchmark/runtime/http/rusthttp/src/lib.rs#L29)

HTTP runtime 使用 `chars > 0 || zero_chars` 决定是否追加 `[序号, at, chars]`。因此后续看到的只有“发生了输出”，不能区分正文、reasoning 或工具。[采样与触发器](../../perf_benchmark/runtime/http/rusthttp/src/http.rs#L322)

零字符标记目前还要求消费者及时取走并清空，避免下一帧继承旧状态。这种配套调用要求属于接口复杂度，适合用单次明确返回值消除。

### 3.2 当前 Chat 与 Responses 不对称

| 事件/结果 | Chat 当前行为 | Responses 当前行为 |
| --- | --- | --- |
| 非空正文增量 | 累计字符，记录输出 sample | 同样处理 `response.output_text.delta` |
| 非空 reasoning 增量 | 累计 reasoning 字符，形成 sample | 接受 reasoning 事件，但返回 0，不形成 sample |
| 工具增量 | 名称/参数累计字符；非空工具数组即使无字符也可算 streamed output | 参数 delta 设置 tools 标记，但返回 0，不形成 sample |
| role-only / usage / finish 等 | 不建立输出 sample | 对已支持的结构事件不建立 sample |
| 特定空字符串输出 | `content:""` 且没有 role 的已支持形式可形成零字符 sample | 没有相同的额外标记路径 |
| refusal 增量 | 当前核心输出累计没有单独纳入 refusal 字段 | 当前接受 refusal 事件，但不形成 sample |
| 含工具的最终 `output_kind` | Decoder 未设 kind，HTTP runtime 将空 kind 归为 `text` | `text && !tools` 才是 `text`，否则 `non_text` |

依据：[Chat decoder](../../perf_benchmark/plugins/executor/openai_chat/rust/src/decoder.rs)、[Responses decoder](../../perf_benchmark/plugins/executor/openai_responses/rust/src/decoder.rs)、[HTTP 最终 kind](../../perf_benchmark/runtime/http/rusthttp/src/http.rs#L403)。Responses 的 reasoning 边界已有[协议说明](../../examples/protocol/README.md#L33)和[对应测试](../../perf_benchmark/plugins/executor/openai_responses/rust/tests/protocol.rs#L75)，不是本报告已复现并修复的运行故障。

这里有两类差异：**哪些帧被采样不同；采样后哪些指标允许计算也不同。** 仅统一 `chars` 或仅增加 enum，解决不了后一类问题。

### 3.3 采样已经有原生连续存储，应保留

Rust 使用 `Vec<[i64; 3]>`。`OutputSamples` 持有该内存，并提供只读 buffer；索引时才构造所取行的 Python tuple。请求完成时没有把整个事件流主动展开成 Python 对象列表。[OutputSamples](../../perf_benchmark/runtime/http/rusthttp/src/binding.rs#L375)

Python runtime 从首尾 sample 取时间，`len(samples)` 得到事件数，再交给不可变事实。[runtime 结果映射](../../perf_benchmark/runtime/http/rust_executor.py#L100)、[测量事实](../../perf_benchmark/pipeline/results/measurement.py)

随后 Metrics 的 `itl_values` 会按事件序号排序，生成间隔；Backend 将间隔物化并聚合。因此，“完成结果交接不复制整条流”和“整个统计流程没有 Python 对象开销”是两回事。[ITL 计算](../../perf_benchmark/plugins/metrics/standard/formulas.py#L157)、[Backend 消费](../../perf_benchmark/plugins/metrics/standard/backend.py#L168)

## 4. Recipe 与我们到底差在哪里

Recipe 的实际处理方向是：

```text
推理后端 InferenceChunk
    → 增量解码 / 模型格式 OutputParser
    → 统一 OutputChunk
    → 各 API 的 ChunkGenerator
    → SSE / 协议响应
```

`OutputChunk` 明确区分 `Start`、`Content`、`Reasoning`、`ToolCallBegin`、`ToolCallNamed`、`ToolCallArgumentsDelta`、`Finish`。其接口还约束开始/结束的次数及工具事件顺序。事件可以携带文本、logprobs、usage 等信息。[官方事件与顺序契约](https://github.com/deepseek-ai/deepseek-recipe/blob/935817c66f5d6e64838f419692545f06787e485f/deepseek-recipe/src/stream/mod.rs#L53)

| 对比项 | Recipe | 我们 |
| --- | --- | --- |
| 输入 | 后端提供的文本/token chunks | 已包装的 HTTP/API 响应 |
| 解析目标 | 识别模型特殊格式，产生通用输出 | 识别 API 字段，形成测量事实 |
| 中间结果 | 携带内容的语义事件 | 字符增量、完成标记、额外零字符标记 |
| 下游 | 再组织成各种协议 | 记录接收时间，计算指标与场景触发 |
| 拆分事件的自由度 | 为协议输出需要拆出工具开始/名称/参数等 | 不能把同一接收帧拆成多个有独立时间的测量事件 |
| token 来源 | 后端可以直接交 token IDs 或 token_count | 通常只有最终 API usage |

后端 chunk 类型见[官方 InferenceChunk](https://github.com/deepseek-ai/deepseek-recipe/blob/935817c66f5d6e64838f419692545f06787e485f/deepseek-recipe/src/stream/inference.rs#L29)，组合过程见[官方 processor](https://github.com/deepseek-ai/deepseek-recipe/blob/935817c66f5d6e64838f419692545f06787e485f/deepseek-recipe/src/stream/processor.rs)。

**适合借鉴的是“先识别语义，再交给下游处理”的 Interface；不适合照搬的是模型输出解析器和完整内容事件管线。** 我们的新增语义应来自已有协议字段的确定性识别，不调用 TypeSafe 或其他模型判断协议、usage、计时或成功状态。

## 5. 推荐改造：三个职责层，沿用现有 Module

### 5.1 第一层：协议 Adapter 返回一帧的紧凑效果

替换现有返回值，概念上包含：

```text
DecodedFrame
  output_components：本帧输出类型的位标记，可同时包含多个
  delta_chars：本帧新增输出字符数
  completed：协议是否完成
```

错误仍通过当前错误返回表达。usage、finish reason、续聊内容等仍由协议 Decoder 的请求级状态负责，最终结算；无需为每帧复制这些对象。

推荐输出分类包括正文、reasoning、工具输出、refusal，以及已有明确协议约定的零字符输出。具体位值由实现统一定义；`0` 表示这帧没有应采样输出。普通 Start、角色声明、usage、完成、ping 属于控制信息，不进入输出样本。

同帧可以既有输出又带完成状态；不能设计为“输出或完成二选一”。同帧同时有正文与 reasoning 时，返回组合标记，仍只产生一个 sample。

直接删除 `take_zero_char_streamed_output()` 及其可遗留状态，不增加兼容 wrapper、旧模式或自动探测路径。

### 5.2 第二层：公共 runtime 负责接收时间、采样与场景触发

统一规则为 `output_components != 0` 时追加一条输出采样，而不是检查字符数。**类型决定是否有输出，字符数只是内容大小事实。**

建议采样改为三元组 `(received_ns, delta_chars, output_components)`，序号由位置推导，保留 24 字节原生行宽。公共 runtime 同时按位合并请求级 `output_components`，供最终指标资格判断和结果读取使用。

必须坚持这些约束：

- `received_ns` 继续在应用读取字节后、framing/JSON 解析前冻结；不在创建新类型时重新取时间。
- 一个网络读取含多个完整输出帧时，可以有多个 sample 共用时间戳；ITL 为 0 不应人为改成正数。
- 一个 SSE 帧含多个内容类型或多个工具片段时，只建立一个 sample。不能按类型/工具数量增加事件数。
- 终态里重复的完整正文、工具参数、reasoning 快照不再累计为新增输出，避免 delta 和终态全文重复计量。
- 部分取消/失败仍保留已经观测到的 samples、类型与 usage；未收到 usage 时保持未知。

### 5.3 第三层：Metrics 定义窗口与资格，不再用 text/non_text 代替语义

建议用明确的 `output_components` 替换当前请求级 `output_kind` 二分类。空标记表示尚未观测到这些生成输出，不代表请求不存在。Embeddings/Rerank 的非流式行为继续由 response mode 和其协议事实决定，不强行套会话事件。

主输出事件口径建议覆盖正文、reasoning、工具输出和 refusal；零字符输出仅按已支持、可测试的协议约定识别。TTFT 表示“客户端首个可观察输出事件”，不是“用户首个可见答案”，也不是“后端首个真实 token”。

如果以后确有“首个正文何时可见”的产品需求，可基于类型投影形成独立指标；本方案不预先增加一套每类型指标、配置过滤器和展示页面。

## 6. 事件映射规则必须先写清

| 协议事实 | 推荐采样方式 | 注意事项 |
| --- | --- | --- |
| 非空正文 delta | 正文输出，一帧一次 | Unicode 字符计数，不是 token 数 |
| 非空 reasoning delta/summary delta | reasoning 输出，一帧一次 | 仅计算已知增量事件；done 全文不重复计算 |
| Chat 非空 tool_calls/function_call delta | 工具输出，一帧一次 | 保留当前已验证的 streamed-output 约定，包括无字符的工具公告 |
| Responses 新增 function_call item | 工具公告，一帧一次 | 对应工具输出已开始；普通 message item/角色结构不算 |
| Responses 非空工具参数 delta | 工具输出，一帧一次 | 残缺 JSON 参数片段不是错误，不逐片段解析成完整参数对象 |
| 非空 refusal delta | refusal 输出，一帧一次 | 不能把完成事件中的重复全文再当输出 |
| Chat 已支持的无 role 空字符串输出形式 | 零字符输出，一帧一次 | 这是协议观察约定，不宣称客户端识别到了一个真实 token |
| role-only / usage-only / ping / 空 delta | 不采样 | 仍按协议维护必要状态 |
| done / completed / failed / incomplete | 更新终态或错误 | 不能因为它是 SSE 事件就增加输出数 |
| 非流式完整响应 | 累计最终内容/usage | 不伪造正文内部事件或流式 TTFT/ITL |

工具公告被列为可观察输出，是为了保留当前 Chat 已采用的服务压测语义，并使 Responses 有对应映射。**这是一项明确的度量约定，不是工具公告必然对应一次模型 token 生成的断言。** 如果改成“只有非空工具参数才算”，Chat 现有口径也会变化，不能作为纯接口整理悄悄引入。

协议 Adapter 保留必要的增量状态，区分新增工具片段与终态快照；不把 Recipe 的全部模型特殊 token 状态机搬过来。未知、不支持的语义仍按明确协议边界处理，不靠 AI 或猜测填充。

## 7. 为什么删除每样本序号是可行的，有什么前提

生产路径里 sample 的序号就是 `out.samples.len() + 1`，并按单个 HTTP 响应的接收顺序追加。它没有独立于数组位置的信息价值。因此可用该整数的位置保存类型。[当前追加逻辑](../../perf_benchmark/runtime/http/rusthttp/src/http.rs#L328)

但当前 Metrics 接口允许以 event_index 排序。现有 [ITL 测试](../../tests/metrics/test_request_itl.py#L25)还专门输入了乱序列表。删除序号是一次真实契约收紧：

1. 所有样本生产者必须提供接收顺序，时间允许相同，不能倒退；不按工具 ID 或类别重排。
2. Native vector 自然满足顺序；从 bytes 等构造样本的入口应验证新格式、类型标记及时间顺序。
3. Metrics 直接按顺序遍历，删除按序号排序；乱序输入测试改为验证入口拒绝错误输入，而不是删掉顺序正确性的要求。
4. Python 索引位置、buffer 解释、fixture、序列化交接全部同步更新。旧三元组与新三元组长度相同，尤其不能仅凭“长度为 3”判断版本。Native 扩展应暴露一个固定 sample-format 标识，由 runtime 在启动时校验一次；旧二进制或跨进程格式不匹配直接失败。该标识是内部数据契约，不是用户配置，也不增加兼容路径。

如果实际上仍有一个必须支持独立序号/乱序样本的生产者，应保留序号并采用四字段方案。当前核查到的 HTTP 生产路径没有这个需求；实施时仍需完整检查测试、fixture 与进程交接消费者。

## 8. 指标到底会怎么变化

以下先讨论**给定相同接收时间、相同终态和相同 server usage，只改变事件分类**的数学结果。真实运行的客户端开销与取消行为另行分析。

设 `s` 为请求开始，`f/l` 为选中输出事件的首尾时间，`e` 为协议完成，`N` 为服务端 completion tokens，`E` 为输出事件数。当前主要公式来自 [request_values](../../perf_benchmark/plugins/metrics/standard/formulas.py#L84)。

| 指标 | 公式/条件 | 统一输出事件后的影响 |
| --- | --- | --- |
| TTFT | `f-s` | Responses reasoning/工具更早进入时可能下降；此前工具输出的不可用状态可变为可用 |
| ITL | 相邻 sample 时间差 | 新增 reasoning/工具间隔；均值和 P99 都可能升或降，不代表真实 token 间隔 |
| TPOT | `(l-f)/(N-1)`，需要流式、至少两事件、N>1、l>f | 窗口可能扩大，数值上升；仍是既有服务压测近似口径 |
| time_to_last_output | `l-s` | 新增更晚输出时增加；未改变尾输出时不变 |
| response_drain | `e-l` | 尾输出推进后减少；usage/完成仍只进入 drain 和 E2E |
| E2E | `e-s` | 固定接收时间和终态下不变 |
| prefill_throughput | `prompt_tokens / TTFT` | TTFT 降低时上升；只是客户端首输出等待窗口代理，不是纯 GPU prefill 吞吐 |
| decode_throughput | `(N-1)/(l-f)` | 窗口扩大时下降；不是实际引擎逐 token decode 速度 |
| output_tokens_per_event_estimate | `(N-1)/(E-1)`，当前还要求 N>=E>1 | 事件增加时降低，或因事件多于 token 变 unavailable |
| speculative_acceptance_proxy | `1-1/event_yield` | 随上述估值变化；不能解释成实测投机解码接受率 |
| 请求级/Trial/Run 分位数 | 相应 eligible 样本集合的分布 | 数值和可用样本覆盖均可能变化，不能只比较平均值 |
| Session 首轮/后续轮 TTFT | 来自相应 Turn 的首输出 | 继承其事件口径变化 |
| Effective/Active prefill/decode/total | 依据首输出、尾输出划分时间区间并积分 | 阶段边界、速率及 active 时间都可能变化，不能声称积分后必然抵消 |

Effective/Active 的实际区间见 [phase_rates](../../perf_benchmark/plugins/metrics/standard/phase_rates.py)，Session/聚合指标见 [distribution_calculations](../../perf_benchmark/plugins/metrics/standard/distribution_calculations.py)。

建议统一后，流式工具输出也可以提供 TTFT/ITL；TPOT/decode 仍需足够事件、递增时间及正式 completion usage，缺一则 unavailable。采用同一完整输出窗口时，不能拿只含正文的分子搭配包含 reasoning/工具的总 completion tokens，又称其为正文 token 速度。服务报告的计数与我们选定的协议事件窗口依然是两类事实；首块多 token 等既有限制仍存在。

### 8.1 一个可核算的例子

**以下为假设时间线，不是性能实测。** 请求在 0 ms 发出；reasoning 在 100、200、300 ms 到达；正文在 600、700 ms 到达；协议在 800 ms 完成。服务报告 prompt=1000、completion=101。

| 指标 | 当前 Responses：只采正文 | 统一后：reasoning + 正文 |
| --- | ---: | ---: |
| 输出事件数 | 2 | 5 |
| TTFT | 600 ms | 100 ms |
| ITL 列表 | 100 ms | 100、100、300、100 ms |
| TPOT | 1 ms/token | 6 ms/token |
| prefill_throughput | 1666.67 token/s | 10000 token/s |
| decode_throughput | 1000 token/s | 166.67 token/s |
| E2E | 800 ms | 800 ms |
| response_drain | 100 ms | 100 ms |
| tokens/event 估值 | 100 | 25 |
| speculative proxy | 0.99 | 0.96 |

模型、网络、总 token 数都没有变，多个指标仍可大幅变化。因此必须把“修正计量口径”和“执行性能提升/回退”分开验收。

### 8.2 Goodput/SLO 有两条现存路径，不能混为一谈

- `metrics.goodput.rules` 对标准 TTFT/TPOT/E2E 列做门槛判断。事件口径会改变命中数、missing 数、goodput_rate/percentage，以及 Sweep 的通过/失败与容量选择。[当前规则路径](../../perf_benchmark/plugins/metrics/standard/window_calculations.py#L249)
- `--goodput` 对应 `goodput_slos` 的 serving 对照路径，目前使用 `(E2E-TTFT)/(N-1)` 计算其 TPOT，并对 N<=1 使用自身的既定规则。它不是标准 TPOT 的 `(last-first)/(N-1)`。[serving 取数](../../perf_benchmark/plugins/metrics/standard/window_calculations.py#L346)、[对照公式](../../perf_benchmark/plugins/metrics/standard/goodput.py#L81)

在上述例子里，标准 TPOT 为 1→6 ms，而 serving TPOT 为 2→7 ms。这是两条路径原有的公式差异，不是本次方案建议新增的兼容模式。实施时分别验证事件变化对两者的影响；不顺便把既有对照指标合并或改名。

## 9. 会不会改变实际负载？会，特定场景下会

`after_outputs` 与 `after_first_output_ms` 就在追加 sample 的路径上触发。[触发逻辑](../../perf_benchmark/runtime/http/rusthttp/src/http.rs#L328)

例如某 Responses 请求有很多 reasoning 事件：当前 `after_outputs: 5` 可能等到第 5 个正文事件；统一后可能在第 5 个 reasoning 事件就取消。由此可能改变：

- 取消/故障的时间和已读正文长度；
- 是否收到最终 usage，因此正式 token 指标的覆盖率；
- Attempt 状态、重试时机、Session 后续轮输入与启动时间；
- 连接后续清理、客户端占用、服务端实际生成负载；
- E2E、请求吞吐、token 吞吐和容量结果。

因此“E2E、usage、吞吐不变”只适用于固定输入重放、没有这类行为分支且忽略资源扰动的比较，不能作为全场景承诺。建议 `after_outputs` 一律明确为**规范化输出事件数**，一帧多类型仍只算一次；不保留“旧正文计数模式”开关。

## 10. 性能影响：分别看类型、事件数与统计

### 10.1 类型表达本身

`DecodedFrame` 是少量整数/标记，复用已有 JSON 解析结果。无需新增一次 JSON parse、逐事件异步队列、Python 回调、String 克隆或第三方包。位标记可以由现有语言能力表达。

但这只是设计上的成本约束，不是已经测得“零开销”。Responses 此前忽略的 reasoning/工具片段若现在要统计 Unicode 字符，就会增加字符扫描；新增状态判断也有实际成本。

### 10.2 原生采样布局的选择

| 表示 | 原生每 sample 数据量 | 分析 |
| --- | ---: | --- |
| 当前 index/time/chars | 24 字节 | 无逐事件语义 |
| 保留 index 并加 i64 类型 | 32 字节 | 同事件数时原生行数据增加 33.3% |
| 推荐 time/chars/type | 24 字节 | 用有序位置表达序号，保留逐事件语义 |
| 完整字符串/对象事件流 | 与内容和对象数量相关 | 对现有压测热路径没有必要 |

假设同时保留 1000 条请求、每条 4096 个 sample：当前原生行数据约 93.75 MiB；四字段方案额外约 31.25 MiB；推荐方案不因标签本身增加原生行数据。这里仅计算元素 payload，不包含 Vec capacity、其他状态、排队事实、Python/Arrow/DuckDB 内存或观察器。

### 10.3 真正可能放大的，是事件数量

假设每请求 600 个 reasoning 事件、40 个正文事件：当前 Responses 保留 40 条；统一后保留 640 条。即使每条仍为 24 字节，单请求原生行数据也从 960 字节变成 15360 字节，是原来的 16 倍。

JSON/SSE 字节原本就要读取与解析，但现在这些事件还会进入 samples、Python 索引、ITL 间隔物化与 DuckDB 聚合。对长 reasoning、高并发，这是必须实测的主要风险。

### 10.4 Metrics 有一个可顺势简化的位置

当前 `itl_values` 排序时会遍历 `OutputSamples`，构造所需 Python 行并排序；Backend 随后物化 intervals。新契约下接收顺序已经由生产者保证，可以删除按序号排序及排序所需的临时行集合，直接按顺序计算间隔。

这能减少不必要的物化和排序工作，但不能预先宣布总体一定更快：事件数增加可能远大于这项节省；现有已排序输入的排序本身也有快速路径。是否进一步用原生 buffer 计算 intervals，应以剖析结果为依据，不在此次方案中额外建设第二套 Metrics 实现。

### 10.5 存储与 Observer

当前 `ResponseTrace` samples 是 runtime/Metrics 事实，不是把每条 sample 原样写进 SQLite 的事件表。SQLite 主要保存请求级首尾时间、事件数、字符数、usage、指标等；`trace_json` 表达的是 TraceContext，不能把它误当成完整输出 sample 存储。[SQLite layout](../../perf_benchmark/plugins/saver/sqlite/layout.py)、[实体编码/读取](../../perf_benchmark/plugins/saver/sqlite/entities.py)

建议仅把请求级 `output_components` 摘要纳入原有请求事实；不增加原始 SSE 存储或永久逐事件表。Metrics 临时 DuckDB 的 ITL 数据量会随事件数增加，即使最终 SQLite 没有逐事件表，也会增加内存/磁盘及聚合压力。

Observer 当前最多从一次被采样 Attempt 提交 512 个时间戳，且带 truncated 信息。继续保留这个上限和批量交接，只更新时间戳在新三元组中的位置；不增加逐事件 IPC。新增事件会使上限更早达到，不能把观察器截断数据当作完整正式 ITL。[现有诊断投递](../../perf_benchmark/pipeline/results/metrics.py#L122)

此外，即使当前 sample 的 `at` 在解析前已冻结，额外处理仍可能让后续 socket 读取更晚，或让 Metrics 队列积压、触发背压。因此类型整理的正确取时只能保护取时语义，不能证明对尾延迟无扰动。

## 11. 具体涉及哪些文件与行为

| 位置 | 必要改动 |
| --- | --- |
| `runtime/http/rusthttp/src/lib.rs` | 用明确帧结果替换 tuple + 零字符旁路；最终结果携带类型摘要 |
| 五个协议 `rust/src/decoder.rs` | 各自输出类型标记；Chat/Responses 统一映射；Completions 正文标记；Embeddings/Rerank 不伪造流事件 |
| `rusthttp/src/http.rs`、`types.rs` | 采样判定、三元组新含义、类型摘要、触发器计数，保持原始取时和取消清理职责 |
| `rusthttp/src/binding.rs`、`runtime/http/native_result.py` | 原生 row 语义、输入验证与请求结果交接；保持只读 buffer 与按需索引 |
| `runtime/http/rust_executor.py` | 从新位置读取首尾时间，转交类型摘要 |
| `core/models.py`、`pipeline/results/measurement.py`、`metrics.py` | 请求事实字段和 sample 契约；保持 Turn/Attempt 与最终尝试归属；诊断时间戳位置 |
| `plugins/metrics/standard/` | 统一资格、ITL 遍历、临时 schema、phase rates、分布、分组、Session 指标、两条 goodput 路径的验证 |
| `plugins/saver/sqlite/` 与 ResultReader | 字段布局、编码/读取、schema 和 measurement contract 更新 |
| `app/results/projections.py`、Exporter/Workbench | 清除将 text/non_text 当作唯一资格依据的逻辑；准确标注首输出含义 |
| 协议/Runtime/Metrics/Saver/场景/端到端测试与 fixtures | 三元组位置、事件资格、终态、取消触发、指标公式与 unavailable reason |

这不是只改一个 Decoder enum 的局部补丁，但职责仍局限在现有 Module，Loader/Normalization/Selector 的输入准备接口不需要改造。

移除旧 `output_kind` 契约和旧 sample 解释时，同步更新全部调用方；不保留新旧解释器。schema/measurement contract 从实施时最新版本递增，旧结果明确拒绝；不写 migration、不把旧数据猜成新事件类型。当前核查值见 [schema.py](../../perf_benchmark/plugins/saver/sqlite/schema.py#L10)。

## 12. 如何验证，才能区分语义变化和性能变化

### 12.1 先固定可独立断言的协议样本

覆盖纯正文、reasoning 后接正文、工具公告与参数、并行工具、混合类型同帧、refusal、零字符输出、role/usage/ping、done 全文重复、终态缺失、截断 JSON、取消和错误。为 Chat/Responses 生成对应的 API 帧，但预期事件表和指标由测试独立定义，不与解析器共用判定函数。

分片/合并网络读取的测试应验证语义序列和计数一致；接收时间仍按每个完整帧实际完成的读取时刻定义，不能要求不同真实网络送达安排下的时间戳永远相同。同一次读取里的多帧应允许相同时间。

### 12.2 接口整理与事件口径分别验收

- 对原本就识别的正文和 Chat 现有输出，核对新表示能保留相同的已观测时间、usage、终态和原有数学结果。
- 对新增 Responses reasoning/工具/refusal，明确列出新增事件、资格和预期指标，不能把数值变化记为速度提升或性能回退。
- 对 after_outputs/after_first_output_ms，检查事件计数、触发时间、部分 usage、重试及 Session 后续行为；这属于负载语义变化。
- 对 Turn/Attempt、Trial/Run、分组、Session、Effective/Active、标准 goodput 与 serving goodput 分别核对，并验证缺事实不会变成 0 或通过。

这是对同一最终设计的验证拆分，不要求长期保留两种运行模式，也不添加配置层。

### 12.3 再做完整生产路径的同条件性能对照

使用现有 [client saturation](../../benchmarks/client_saturation.py)、[client overhead](../../benchmarks/client_overhead.py)、[writer capacity](../../benchmarks/writer_capacity.py) 与相应测试入口，覆盖：短正文高 RPS、长 reasoning、高并发长输出、工具场景、取消/重试，以及 Observer 关闭/开启的分别比较。

既看固定输入重放下的解析/采样成本，也看完整 `scheduler → runtime → Metrics → Saver` 路径。记录客户端 CPU/RSS、loop lag、可维持发放速率、吞吐、TTFT/E2E P99、服务端 write/flush 阻塞、Metrics 队列和落盘积压。对会改变计量窗口的 reasoning 样本，用预定时间线核对事实；不能仅用改前改后的 TTFT 数值判断客户端是否变快。

保留仓库现有性能和准确性门槛，交替重复对照，不用删减事件、放宽阈值、重试覆盖失败样本来证明优化。原始 benchmark 数据留在本地 artifact，不整批加入 Git。

## 13. 本次建议的范围

推荐推进的是：**紧凑帧结果 + 有序三整数类型采样 + 统一生成输出口径 + 全链路契约更新和验证。**

收益是 Chat/Responses 的事件与指标资格一致，零字符输出不再依赖额外取标记调用，并保留逐事件类型而不扩大原生行宽。主要风险是新增事件量、ITL 统计负担、取消场景负载变化、历史结果不可直接混比，以及并行修改中的 schema/公式接口冲突。

本报告没有测得任何提速比例，也没有执行上述实现或验收测试。当前仅新增本文档；其他代码、配置、测试与工作区改动未由本次编辑。
