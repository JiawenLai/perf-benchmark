# 服务压测指标对照

本文固定 TTFT、ITL、TPOT、E2E 和 goodput 公式，并写出与 vLLM bench serve、SGLang bench_serving 的结束点差异。这些公式自 `standard-window-v8` 起未改单位或分母。`standard-window-v9` 增加 Effective/Active 时间加权吞吐和 `effective_latency`。`standard-window-v10` 不改这些代数，只把「输出事件」收成 Chat 与 Responses 共用的组件掩码，因此带 reasoning 或工具参数的 Responses 流和 v9 结果不能混读。当前 `standard-window-v15` 将显式 `stop` 且完整结束的零输出 Chat 流纳入成功统计，延续 v14 对完整零输出 Completions 的处理，保持零输出事件和 TTFT 等不可用；v13 的 Responses 预算终态成功人口、空成功人口 token 均值 unavailable/no_samples 和真实失败 usage 保留语义继续保留。v12 的精确 hold、负载起点与流量/输出边界占用、v11 的 Session 到达滞后资格及传输延迟公式保留。SQLite schema 为 24。GuideLLM 与 AIPerf 的逐请求延迟对照沿用 2026-10-13 本地快照结论，见 [跨工具契约](research/cross-tool-metric-contracts-2026-10-13.md)。Effective/Active 对照的是 AIPerf 0.13 文档，不是那份快照里的稳态窗口。

<!-- Output-event invariants: bit values 1/2/4/8; TTFT is the first observable output event; one SSE frame is one sample; ITL 0 is not corrected; TPOT denominator stays completion_tokens-1; schema is 24; current contract is standard-window-v15. -->

上游阅读日期为 2026-10-18：

- vLLM `main` `da9134bc89364465f68aa679564435936d157a14`：`vllm/benchmarks/serve.py` 的 `calculate_metrics`，以及 `vllm/benchmarks/lib/endpoint_request_func.py` 的 OpenAI Chat / Completions 请求函数。2026-10-17 的结束点结论在这一版上仍然成立。
- SGLang `python/sglang/bench_serving.py`（树 `4a50cd78`）的 `sglang-oai-chat` 路径与 `calculate_metrics`，以及 `docs/developer_guide/bench_serving.md`。SGLang 树本轮未再改读。

这些页面会变。比较某一部署时应再核对那一版源码，不能把本文的结束点当成所有历史版本。

## 本项目公式

内部样本先用纳秒相减得到毫秒。公开单位只在目录边界转换一次：TTFT 与 E2E 除以 1000 得到秒，TPOT 与 ITL 保持毫秒。

| 指标 | 公式 | 计时点 |
| --- | --- | --- |
| TTFT | `first_output_ns - request_ns` | 请求发出 → 首个可观察输出事件 |
| ITL | 按样本数组顺序，相邻输出事件 `received_ns` 之差，全部间隔放进同一个分布 | 可观察输出事件的接收间隔。同一网络读里的多帧可以共用时间戳，间隔为 0，不另作修正 |
| TPOT | `(last_output_ns - first_output_ns) / (completion_tokens - 1)` | 首个可观察输出事件 → 最后一个可观察输出事件，再除以服务端 completion tokens 减 1 |
| E2E | `response_completed_ns - request_ns` | 请求发出 → 协议完成。流式成功是完整 `[DONE]` 的接收时间 |
| time_to_last_output | 流式 `last_output_ns - request_ns`；非流式等于 E2E | 请求发出 → 最后可观察输出，或非流式正文完成 |
| response_drain | `response_completed_ns - last_output_ns` | 最后可观察输出 → 协议完成。仅流式 |

可观察输出事件来自传输层交出 raw bytes 的时刻，并且该 SSE 帧的组件掩码非零。掩码决定是否有输出；`delta_chars` 只记这一帧的新增字符数。同一 SSE 帧里的多种类型按位或成一个样本。内存行是 `(received_ns, delta_chars, output_components)`，仍是 3 个 i64、24 字节。事件序号是数组下标，不再单独存储。

| 位 | 值 | 什么时候置位 |
| --- | --- | --- |
| content | 1 | Chat 上 truthy 的 `content`，以及 `content` 为 `""` 且没有 `role` 的 token。Responses 的 `response.output_text.delta`，空串也算 |
| reasoning | 2 | Chat 上非空的 `reasoning` 或 `reasoning_content`。Responses 的 `response.reasoning_text.delta`，空串也算 |
| tool | 4 | Chat 上非空的 `tool_calls` 或 `function_call`。name / arguments 即使是空字符串也算。Responses 的 `response.function_call_arguments.delta`，空串也算 |
| refusal | 8 | Chat 上非空的 `refusal`。Responses 的 `response.refusal.delta` |

Chat 与 vLLM #62341（merge `dcf8158cdc`，2026-10-19）对 content / reasoning / tool_calls / function_call 使用同一判定。零字符工具公告和空串 content token 是明确的测量约定：掩码非零、`delta_chars` 为 0，不表示「必然等于一个 token」。role + 空 content、空 `reasoning`、空 `tool_calls`（`[]` 或缺省）、空 `function_call`（`{}`）、没有组件位的空 delta、usage、finish、ping 和 `[DONE]` 不建立输出事件，也不进入 TTFT / ITL / TPOT 分子。SSE 注释 `: ping` 不会变成 data 帧。终态全文快照（`*.done`，以及 `response.completed` 里的全文）不重复采样、不重复累计字符。Responses 的 `reasoning_summary_*` 仍是结构事件。

例如，Chat 依次收到角色帧、`{"choices":[{"delta":{},"finish_reason":"stop"}]}`、`completion_tokens=2` 的用量帧和 `[DONE]`，该请求计成功并保留两个生成 token。输出事件和字符数均为 0，E2E 可测，TTFT 为 `no_output_events`，TPOT 和 ITL 为 `insufficient_output_events`。

TTFT 与 ITL 看组件掩码，不看 Turn 的 text / non_text 标签来决定「这是不是一次输出事件」。`output_kind != text` 时，TPOT、prefill throughput 和 decode throughput 仍是 `non_text_output`，不用事件数或零值填造 token 指标。因此只有工具或 reasoning、没有正文的流可以有 TTFT 和 ITL，同时 TPOT 保持不可用。

PyPI `vllm==0.32.0` 没有这条过滤。vLLM 仓内 `rust/src/bench` 自 2026-10-06 起未跟随 #62341，仍把带 `choices` 的 content-free 帧算作 streamed output。本仓库的 Rust Chat decoder 已按该规则过滤。Python 不另做一套 SSE 计数。TTFT / ITL / TPOT / E2E 的公式、单位和分母没有改。

HTTP 200 的 Chat SSE 里，非空 `error` 或扁平 `object: "error"`（EvalScope [#1887](https://github.com/modelscope/evalscope/pull/1887) / v1.14，旧 vLLM 也用后一种）使该请求失败。失败不进入成功数、goodput 或 succeed 分母，已收到的部分输出和 usage 也不计入成功请求的 TTFT 或 completion token 均值。`error: null` 不是这条失败。上面的 TTFT / ITL / TPOT / E2E 公式行不变。

因此在流式文本请求上：

```text
tpot_ms = (time_to_last_output_ms - ttft_ms) / (completion_tokens - 1)
e2e_ms = time_to_last_output_ms + response_drain_ms
```

`response_drain` 留在 E2E 里，不进入 TPOT。首块含多个 token 时，分母仍是 `completion_tokens - 1`，不是“首块真实 token 数之后的剩余 token”。没有首块 usage 这一测量事实，TPOT 不能解释成逐 token 的 decode 时间，ITL 也不能解释成 token 间隔。

非流式、非文本、usage 缺失、输出事件不足或首尾时间不递增时，相应指标为 unavailable，并保留 reason。不把非流式 TTFT 设成 E2E，不把 `completion_tokens <= 1` 的 TPOT 设成 0，也不用本地 tokenizer 或事件数填造服务端 token。

## 服务端 queue 与 server TTFT（诊断，≠ client TTFT）

vLLM [#55809](https://github.com/vllm-project/vllm/pull/55809)（2026-10-22 合入）在 Chat Completions 与 Completions 的最终 usage chunk，以及非流式响应正文上，可以带 per-request `metrics`。字段是毫秒：`queue_time_ms`（调度队列等待）和 `time_to_first_token_ms`（从被调度到服务端首 token）。本项目在该对象出现时抽出两个**可选**逐请求字段，公开单位与 client TTFT 相同，是**秒**（毫秒除以 1000）：

| 字段 | 含义 | 单位 |
| --- | --- | --- |
| `server_queue_time` | 服务端调度队列等待 | s |
| `server_ttft` | 服务端从调度到首 token | s |

这两个字段 **不是** client `ttft`。client TTFT 仍是「首个可观察输出事件 − 请求发出」。分解是：

```text
client_ttft ≈ server_queue_time + server_ttft + frontend/network
```

残差 `frontend/network` 包含 tokenization、chat template、多模态预处理、detokenize 和网络，不是第三条已发布指标。不要用 `server_ttft` 替换 client TTFT，也不要把它放进 goodput、SLO 或 headline 表。控制台不汇总 server_* 的均值或 P99。上面的 TTFT / ITL / TPOT / E2E 公式行、单位和分母都不因这两个字段改变。

服务端必须打开 per-request metrics，否则响应里没有 `metrics`，两个字段都省略：

```bash
vllm serve … --enable-per-request-metrics
```

高并发下这个服务端开关会增加 CPU 开销。带上它的运行是诊断，不是 headline 性能数字。没有客户端开关：服务端没发 metrics，或对象里没有可用的 queue / TTFT（`null`、布尔、字符串、仅 speculative decoding）时，两个字段都不写入。一边有有限数值、另一边没有时，两边都落盘，缺失的一边 statistic `value` 为 null，reason 为 `server_metric_not_reported`。数值 0 是测到的 0 秒，不是缺失。多个带 `metrics` 对象的 chunk 以最后一个为准；`metrics: null` 不抹掉已经读到的值。默认报告在没有这些 metrics 时不增加必填字段。

## 工具参数分片与 ITL / TPOT

ITL 是相邻输出事件的接收间隔，单位毫秒。非空 `tool_calls` 增量算一次输出事件：`delta.tool_calls` 数组非空即算，`function.name` 与 `function.arguments` 即使是空字符串也算。Responses 的 `response.function_call_arguments.delta` 同样算一次，空串也算。因此每一片工具参数增量都进入 ITL 池。ITL 样本数是输出事件数减 1。Chat 的 `reasoning` 与 Responses 的 `response.reasoning_text.delta` 都进入同一 ITL 池。

TPOT 分母仍是服务端 `completion_tokens − 1`。分子仍是首个输出事件到最后一个输出事件的时间。输出事件数不代替这个分母，本地 tokenizer 也不把拼好的 arguments 再数一遍。缺 usage 时 TPOT 保持 `usage_not_reported`。`output_kind` 不是 `text` 时 TPOT 仍是 `non_text_output`。

这条读法不改 TTFT、ITL、TPOT 的代数或单位。v10 改的是哪些帧算进分子。

### Chat 与 Responses 的统一事件语义

Chat 与 Responses 使用同一套组件位。带 reasoning 或工具参数流时，两边的 TTFT 起点都是客户端第一个可观察输出事件，ITL 样本集合都是掩码非零的帧。Responses 的 `output_chars` 仍只累计 `output_text`；reasoning、tool 和 refusal 的大小记在该样本的 `delta_chars` 上，终态快照不再加一遍。不按类型拆 TTFT，也不提供按位过滤的界面。

## vLLM bench serve

下表是 2026-10-18 `da9134bc` 的读法，早于 #62341。`dcf8158cdc` 之后，vLLM main 的 Chat 客户端不再把 content-free chunk 算作 streamed output；`vllm==0.32.0` 和未更新的 `rust/src/bench` 仍是下表这行行为。本项目 TPOT 公式没有因此改写。

Chat 与 Completions 默认 `stream: true`。`st = time.perf_counter()` 在 `POST` 之前。

| 名称 | 2026-10-18 `main` `da9134bc` 的结束点 |
| --- | --- |
| TTFT | 第一个 `choices` 非空的 SSE JSON。Chat 不要求 `delta.content` 非空，因此 role-only 可以开始 TTFT。不读取 `reasoning_content`。 |
| ITL | 后续每个 `choices` 非空 JSON 与上一时间戳的差，池化到一个列表。空 content 的 finish 帧也算一个间隔。 |
| latency / E2EL | 最后一个 `choices` 非空 JSON 的时间减 `st`。usage-only 与 `[DONE]` 不推进这个时钟。 |
| TPOT | `output_tokens > 1` 时 `(latency - ttft) / (output_tokens - 1)`，进入 TPOT 分布。`output_tokens <= 1` 不进入该分布；goodput 仍把该请求的 TPOT 当作 0。 |
| output tokens | 优先用响应 usage。缺失时用 tokenizer 重数 `generated_text`；没有 tokenizer 时用 1。 |
| request throughput | 成功数 / 整个 benchmark 函数的墙钟，含任务发放与 `gather` 收尾。 |
| request goodput | 配置了 `--goodput ttft:<ms> tpot:<ms> e2el:<ms>` 时，成功请求里同时满足已给上限的个数 / 同一墙钟。未配置则不报告。 |

`calculate_metrics`（`serve.py` 约 639–648 行）把 `outputs[i].latency` 放进 E2EL 列表，并在 `output_len > 1` 时计算 `(latency - ttft) / (output_len - 1)`。因此 vLLM 公开的 `(E2EL − TTFT) / (output_tokens − 1)` 就是这个 latency 跨度，不是 HTTP 协议完成跨度。

Chat 与 Completions 的结束时钟都只在 `choices` 分支里推进：

- Chat（`endpoint_request_func.py` 约 427–460 行）对非 `[DONE]` 帧取时间，但 `most_recent_timestamp = timestamp` 写在 `if choices` 内。源码注释写明只有 token chunk 推进请求结束，尾部 usage chunk 不带 token。`latency = most_recent_timestamp - st`。
- Completions（同文件约 251–286 行）只在 `choices` 内取时间并更新 `most_recent_timestamp`。注释允许空 `text`，例如 special token。usage 分支只读 `completion_tokens`。
- 两条路径都不让 usage-only 或 `[DONE]` 推进 latency。在这一版上，空 content 的 `choices` 帧仍然推进：Chat 不要求 `delta.content` 非空，Completions 不要求 `text` 非空。#62341 之后的 vLLM main Chat 不再如此；`vllm==0.32.0`、未更新的 `rust/src/bench` 和 Completions 仍是这行行为。

当两边选中的首尾帧都是同一批文本输出、且中间没有空 `choices` 帧时，vLLM 的 `(latency - ttft) / (output_tokens - 1)` 与本项目 TPOT 同值。下列情况数值应不同，并保留为结束点差异：

- 首帧是 role-only，或末帧是 finish-only：2026-10-18 的 Chat、PyPI `vllm==0.32.0` 和未更新的 `rust/src/bench` 把这些 content-free 帧计入 TTFT、ITL、latency。vLLM main 自 #62341 起与本项目 Chat 一样不计入。Completions 不在 #62341 内，空 `text` 仍可推进。
- 末内容之后还有 usage 或 `[DONE]`：vLLM latency 停在最后 `choices`，本项目 E2E 停在 `[DONE]`。比较延迟时应使用本项目的 `time_to_last_output`，不要拿本项目 E2E 对 vLLM E2EL。
- reasoning 流：本项目把非空 `reasoning` 与 `reasoning_content` 当作输出事件。vLLM #62341 的四键判定含 truthy `reasoning`，不含 `reasoning_content`。`vllm==0.32.0` 不按这四键过滤。
- 单 token：vLLM goodput 用 TPOT 0，本项目该请求的 TPOT 为 unavailable，配了 TPOT 规则则不合格。
- 缺 usage：vLLM 可能重 tokenize，本项目 token 与 TPOT 为 `usage_not_reported`。

## SGLang bench_serving

`sglang-oai-chat` 同时使用 `--request-rate` 与 `--max-concurrency`。流式路径只在 `delta.content` 或 `reasoning_content` 非空时设置 TTFT，并追加 ITL。空 `choices` 与 usage-only 不产生 ITL。

TPOT 仍写成 `(latency - ttft) / (output_len - 1)`。这里的 `latency` 在每个非空 chunk 上更新，包含最后的 `[DONE]` 行。因此 SGLang 流式 TPOT 的分子可以含本项目的 `response_drain`，数值对应 `(e2e - ttft) / (completion_tokens - 1)`，不是本项目 TPOT。ITL 仍应与本项目的输出事件间隔比较，前提是两边都只保留非空 content / reasoning 帧。

`--disable-stream` 的 Chat 路径把 `ttft = latency`，也就是非流式 TTFT 等于总延迟。本项目对非流式保持 TTFT / TPOT / ITL unavailable，reason 为 `non_streaming_response`。E2E 与 `time_to_last_output` 都使用正文完成时间，可以和这条总延迟比较。

SGLang 在部分 OpenAI 后端、且提供 accept length 时，会按 chunk 重新 tokenize，把每个 ITL 除以该 chunk token 数后再按 token 展开。本项目 ITL 不做这步展开。

## GuideLLM 与 AIPerf

2026-10-13 本地快照里：

- GuideLLM `inter_token_latency_ms = (last_token - first_token) / (output_tokens - 1)`，对应本项目 TPOT。它的 `time_per_output_token_ms = (last_token - request_start) / output_tokens` 含首 token，本项目没有同名指标。
- AIPerf 默认 `inter_token_latency = (request_latency - TTFT) / (output_tokens - 1)`，`request_latency` 取最后内容响应，对应本项目 TPOT。`inter_chunk_latency` 对应本项目 ITL。有 per-chunk usage 时，AIPerf 可以用首块真实 token 数做分母；本项目始终减 1。
- AIPerf goodput 是达标请求数 / benchmark duration，对应本项目 `goodput_rate`，不对应 `goodput_percentage`。

## Effective 与 Active

这两个名字是 AIPerf 的时间加权吞吐，不是本仓库的 `overall` / `steady_occupancy` 窗口。

对每个测量窗口，把成功的流式文本请求画成阶梯函数。Prefill 区间是 `[request_ns, first_output_ns)`，速率是已有的逐请求 `prefill_throughput`（prompt tokens / TTFT）。Decode 区间是 `[first_output_ns, last_output_ns)`，速率是已有的 `decode_throughput`（`(completion_tokens - 1) / (last - first)`）。同一时刻的 v(t) 是当时所有该阶段速率之和。

| 指标 | 公式 | 用途 |
| --- | --- | --- |
| `effective_*_throughput` | Σ(v_i Δt_i) / (window_end − window_start) | 容量规划。空闲时间留在分母里 |
| `active_*_throughput` | 同一分子 / 该阶段并发大于 0 的时间 | 阶段峰值。prefill 的空档不进入分母 |
| `effective_latency` | `response_completed_ns - offered_ns` | 含 offer 到真正发出之间的排队和准备 |
| `e2e` | `response_completed_ns - request_ns` | 请求发出之后的协议延迟。对照 effective_latency 看发送前等待 |

`*` 是 `prefill`、`decode` 或 `total`。`total` 把两条阶梯函数相加；Active total 的分母是 prefill 或 decode 任一并发大于 0 的并集，不含 `[DONE]` 之前的 response_drain。逐请求 `prefill_throughput` / `decode_throughput` 的 `am` / `hm` / `twm` 不替换。

没有 `offered_ns` 时，`effective_latency` 为 unavailable，reason 是 `credit_clock_not_observed`。非流式、非文本、usage 缺失仍不编造阶段速率。

和 AIPerf 0.13 的有意差别：

- 窗口是本仓库的测量窗口，`overall` 从最早的 offer/request/session/attempt 时钟起，到最晚完成时间的下一纳秒。AIPerf 的 benchmark duration 是首个 credit 到最后内容响应。
- `offered_ns` 是调度 offer 时刻，用作 credit clock。它早于 admission，因此 effective_latency 还包含 ready window 和正文准备。AIPerf 的 `credit_issued_ns` 由 credit issuer 单独盖戳，`request_latency` 结束于最后内容响应，更接近本仓库的 `time_to_last_output`。
- 不输出阶梯函数的时间加权分位数、`tokens_in_flight`、`*_per_user`，也不把 Console 分成 EFFECTIVE / ACTIVE / USAGE / CACHE / REASONING。按积分之比，per-user 的 Effective 与 Active 会相同，所以没有各做一套。
- 阶段 usage 不完整时整项 unavailable（`partial_usage` 或 `usage_not_reported`），不用已有 usage 的请求单独积分。
- `workload_prompt` 仍是完成 cohort 的 prompt tokens / 窗口时长，不是 Effective prefill。

## Goodput 与吞吐

配置 `metrics.settings.goodput.rules` 后，对 request-start cohort 中的成功请求做 TTFT / TPOT / E2E 的 AND 判定。阈值使用公开单位。

| 指标 | 公式 |
| --- | --- |
| `goodput_qualified` | 全部已配置规则都可观测且通过的成功请求数 |
| `goodput_rate` | `goodput_qualified / window_duration_s`，单位 req/s |
| `goodput_percentage` | `goodput_qualified / admitted`。admitted 含窗口内已开始的失败和取消 |

未配置规则时三者为 unavailable，reason 为 `slo_not_configured`。

`goodput_rate` 与 vLLM request goodput、AIPerf goodput 同形：达标数除以时长。仍然不同的是：

- 时长是正式测量窗口，不是包含准备、warmup 和客户端 `gather` 的整段进程墙钟。
- 百分比分母保留失败和取消。vLLM 的 goodput 只有速率，失败请求只是不进入分子。
- 必需指标不可观测则不合格。vLLM 对不超过一个输出 token 的成功请求使用 TPOT 0，从而可以通过 TPOT 上限。
- 规则支持 `le` 与 `ge`。vLLM CLI 的三个 SLO 都是上限。

## `--goodput`（GuideLLM #1270，`serving-goodput-v2`）

`perf-benchmark run CONFIG --goodput KEY:VALUE ...` 写 serving goodput。键只允许 `ttft`、`tpot`、`e2el`，值是毫秒，例如 `--goodput ttft:2000 tpot:100 e2el:20000`。未传该 flag、也未设置 `goodput_slos` 时，下面的指标不出现。上面的 `goodput.rules` / `goodput_rate` / `goodput_percentage` 不变。公式版本是 `serving-goodput-v2`，对照 [GuideLLM #1270](https://github.com/vllm-project/guidellm/issues/1270)，实现基线是 tip `6ca1b874b4bbf6c4f446bbc8f15d4a94bca7fda2`。它不改 `standard-window-v15` 的 TTFT、ITL、TPOT、E2E 公式、单位或分母。

人口按 GuideLLM #1270，分母不再是包含取消的 `sent`：

| 范围 | 达标（conforming） | 可判定（determined） | 排除 |
| --- | --- | --- | --- |
| 单个目标 `ttft` / `tpot` / `e2el` | 成功且该目标的测量 `<=` SLO（毫秒） | 失败，加上有该目标测量的成功 | 取消；成功但缺少该目标测量 |
| 联合 | 成功且每个已列目标都满足 | 失败，加上每个已列目标都有测量的成功 | 取消；成功但缺少任一已列目标的测量。缺少测量是排除，不是判失败 |

各目标的分母互相独立。缺少 TTFT 的成功请求不进入 TTFT 分母，只要有 E2E 就仍进入 E2EL 分母。联合达标不是各目标比例的平均。失败进入每一个已列目标的分母，并且不达标。取消不进入任何分母。

`output_len <= 1` 时，这条判定里的 TPOT 取 0。公开 TPOT 分布仍把该请求标为 unavailable，不写成 0。这是 tip 上的检查规则；GuideLLM 对单 token 的 TPOT 记为不可判定，本项不跟那一条。`output_len > 1` 时，goodput 的 TPOT 是 `(e2e_ms - ttft_ms) / (output_len - 1)`，不是公开 TPOT 的文本跨度。`response_drain` 不为 0 时两者可以不同。内部样本已经是毫秒。

| 指标 | GuideLLM 对应 | 公式 |
| --- | --- | --- |
| `request_goodput` | request goodput | 联合达标数 / `window_duration_s`，单位 req/s |
| `output_token_goodput` | `output_token_goodput` | 联合达标成功请求的服务端 `completion_tokens` 之和 / 同一窗口时长，单位 tok/s |
| `slo_attainment` | `slo_attainment` | 联合达标数 / 联合可判定数 |
| `slo_conforming` / `slo_determined` | 联合 conforming / determined 计数 | 请求数 |
| `slo_attainment_<key>` | 该目标的 `attainment` | 该目标达标数 / 该目标可判定数。只写出 flag 里列出的键 |
| `slo_conforming_<key>` / `slo_determined_<key>` | 该目标的 `conforming_requests` / `determined_requests` | 请求数 |
| `goodput_slo_<key>_ms` | 目标上限 | 配置的毫秒阈值 |

可判定数为 0 时，对应比例、`request_goodput` 和 `output_token_goodput` 为 unavailable，reason 是 `no_determined_requests`，不写成 0。计数仍写出 0。窗口时长不是有限正数时，两个速率为 unavailable，reason 是 `non_positive_duration`；比例不受时长影响。

`output_token_goodput` 与 `request_goodput` 使用同一个 request-start cohort 和同一个窗口时长。token 是该请求记录的全部服务端 completion token，不按事件时间切分，也不把输出事件数、iteration 或 tokenizer 计数当成 token。这与 `workload_completion` 一样：要么计入服务端 usage 的完整计数，要么整项不可用。可判定人口里达标 token 之和为 0 时，值为 `0.0` 且 available。任一联合达标的成功请求缺少 `completion_tokens` 时，整项 unavailable，reason 是 `usage_not_reported`，不用其余请求的 token 凑一个数，也不记成 0。

服务端在 HTTP 200 内中止、但记录仍是成功时，只要满足已列 SLO，仍计入 good。这与 SGLang #40881 相同；本项不改成功判定。Console 的 Goodput 块打印 overall。每个测量窗口各算一次。SQLite `metric_points` 与 `/api/runs/.../metrics` 读的是同一批点。

`workload_rps` 与 token 吞吐使用窗口内完成且成功的 Turn，token 来自这些请求的服务端 usage，分母是窗口时长。vLLM / SGLang 的 request throughput 与 output token throughput 使用成功数或 token 总量除以 benchmark 墙钟。窗口不同，吞吐不必相等。

分布使用 `stddev_samp` 与 `quantile_disc`。vLLM、SGLang 与 AIPerf 常用总体标准差和线性插值分位数。同一组样本的 P50 / P99 与标准差可以因此不同。均值、最小值、最大值不受这个算法差异影响。

## 数值例子

40 ms 一档、8 个文本输出事件，首事件在请求发出后 180 ms，末事件在 460 ms，`[DONE]` 在 580 ms，`completion_tokens = 8`：

| 量 | 值 |
| --- | --- |
| TTFT | 180 ms（公开 0.180 s） |
| ITL | 7 个 40 ms |
| TPOT | `(460 - 180) / 7 = 40` ms |
| time_to_last_output | 460 ms |
| response_drain | 120 ms |
| E2E | 580 ms（公开 0.580 s） |
| 若误用协议完成时钟 | `(580 - 180) / 7 ≈ 57.143` ms，这不是本项目 TPOT |

这个 57.143 ms 接近“把 `[DONE]` 或延迟 usage 算进 latency”的 SGLang 流式 TPOT，或 2026-10-13 之前会把 usage 帧算进结束时钟的 vLLM Chat。它不证明 40 ms 算错。2026-10-18 的 vLLM `main` 在这个样本上的 E2EL 是 460 ms，TPOT 是 40 ms。

## P0-1 follow-up：主 TPOT 保持文本跨度

Researchy 差距表把验收写成「同一 SSE 样本上 TPOT 与 vLLM `(E2EL − TTFT) / (N_out − 1)` 误差为 0」。上面的 180 / 460 / 580 ms 样本已经满足这句话：八个文本事件就是 vLLM 会计入的 `choices` 帧时，两边都是 40 ms。把本项目协议 E2E 代入同一代数，得到的是 57.143 ms，误差变大，而不是变小。

因此该 follow-up 不改 v8 起锁定的主 TPOT 公式，也不把 `(e2e - ttft) / (completion_tokens - 1)` 当作 vLLM companion 发布。`standard-window-v9` 另增的 Effective/Active 吞吐不是这条 TPOT 对照。`standard-window-v10` 把分子里的输出事件扩成组件掩码，分母仍是 `completion_tokens - 1`。现有事实是可观察输出事件时钟和协议完成时钟。协议完成时钟含 `response_drain`。没有单独的「最后一个非文本 `choices` 帧」时间，不能从现有字段算出真正的 vLLM E2EL，用 E2E 代替会给出错误对照数。可观察输出帧与 `choices` 帧重合时，`time_to_last_output` 就是该 E2EL。

这与 #8 的故意差异冲突，改主 TPOT 的结束点会同时违反两边：

| 候选改法 | 180 / 460 / 580 ms 样本 | 相对当前 vLLM | 相对 #8 |
| --- | --- | --- | --- |
| 保持 `(last_output − first_output) / (completion_tokens − 1)` | 40 ms | 文本帧与 choices 帧重合时误差为 0 | 锁定值 |
| 主 TPOT 改为 `(response_completed − first_output) / (completion_tokens − 1)` | 约 57.143 ms | 把 `[DONE]` 算进分子，偏离 E2EL | 改写锁定公式 |
| 另报一个用协议 E2E 冒充的 `tpot_e2el` | 约 57.143 ms | 名称像 vLLM，数值是 SGLang 的 DONE 跨度 | 平行指标集 |

仍未对齐、且不能在不改测量事实或不改文本 TTFT/ITL 的前提下安全补上的差距，留给 Joseph：

1. 在 2026-10-18 的 `da9134bc` 上，空 `choices` 首帧（role-only）会提前 vLLM TTFT，空 `choices` 末帧（finish-only）会推后 vLLM E2EL 和 ITL。#62341（`dcf8158cdc`）让 vLLM main 的 Chat 客户端跳过这些 content-free 帧；本项目 Chat 与之对齐。`vllm==0.32.0` 和 `rust/src/bench` 仍会计入。这条不改 TPOT 分子、分母或时钟起点。要和 0.32.0 的 role 帧对齐，才需要把 content-free 帧重新算进 TTFT/ITL，那不是本规则。
2. vLLM #62341 的四键判定含 `reasoning`，不含 `reasoning_content`。本项目两者都算输出事件。`vllm==0.32.0` 不按这四键过滤。
3. `output_tokens <= 1` 时，vLLM 的 TPOT 分布不含该请求，goodput 仍把 TPOT 当作 0。本项目该请求的 TPOT 为 unavailable。
4. usage 缺失时，vLLM 可能用 tokenizer 重数 `generated_text`，没有 tokenizer 时用 1。本项目保持 `usage_not_reported`。
5. 差距表里的 `itl_chunk` 与本项目 ITL 是同一份输出事件间隔。不再发布同值别名。

在 Joseph 选择是否为第 1 条增加测量事实之前，这条 follow-up 保持 blocked。选定之前不改公式、单位、窗口、分母或 unavailable 语义。
