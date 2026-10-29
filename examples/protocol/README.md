# Responses reasoning 与 Rerank usage 协议样本

可被现有 Loader / Normalization / Executor 加载的验证样本。Stage 仍是 `openai-responses` 与 `rerank`。测量公式沿用当前 decoder，本目录只固定协议字节和字段角色。

## 数据形状

- `ResponsesReasoningSample` = `{request: ResponsesReasoningRequest, stream: ResponsesReasoningStreamEvent[], nonstream: ResponsesReasoningCompleted}`
- `RerankUsageSample` = `{results: [{index: int, relevance_score: number}, ...], usage: {prompt_tokens?: int, total_tokens?: int}}`
- `ResponsesReasoningRequest` = `{id?: string, input: string}`
- `ResponsesReasoningStreamEvent` = `{type: string, sequence_number?: int, delta?: string, text?: string, response?: ResponsesReasoningCompleted, output_index?: int, item_id?: string, content_index?: int, item?: object, part?: object}`
- `ResponsesReasoningCompleted` = `{status: "completed", output: [ReasoningItem, MessageItem], usage: {input_tokens: int, output_tokens: int, total_tokens: int, input_tokens_details?: {cached_tokens?: int}}}`
- `RerankRequest` = `{id?: string, query: string, documents: [string, ...]}`

`ReasoningItem` = `{type: "reasoning", content?: [{type: "reasoning_text", text: string}]}`。`MessageItem` = `{type: "message", content: [{type: "output_text", text: string}]}`。

## 路径

| 文件 | 形状 | 用途 |
| --- | --- | --- |
| `responses-reasoning.yaml` | Run，`stream: true` | `uv run perf-benchmark run examples/protocol/responses-reasoning.yaml` |
| `responses-reasoning-nonstream.yaml` | Run，`stream: false` | 同一请求集的非流式对照 |
| `rerank-usage.yaml` | Run，`executor: rerank` | `POST /v1/rerank` |
| `data/responses-reasoning.jsonl` | `ResponsesReasoningRequest` | hf-datasets JSONL |
| `data/rerank-random.jsonl` | `RerankRequest` | random-rerank 风格：每行一个 query 加若干 documents |
| `samples/responses-reasoning-stream.json` | `ResponsesReasoningStreamEvent[]` | `reasoning-1` 的 SSE data JSON |
| `samples/responses-reasoning-nonstream.json` | `ResponsesReasoningCompleted` | `reasoning-1` 的非流式 HTTP body |
| `samples/rerank-usage.json` | `RerankUsageSample` | `rerank-1` 的 HTTP body（3 documents，top_n 默认等于文档数） |

Embedding 小样与 Chat / LongBench / Rerank 三套入口的路径见 [M2 场景包](../../docs/m2-scenario-packs.md)。

运行前把 YAML 里的 `base_url`、`model`、`tokenizer_path` 换成目标部署。请求省略 `include_reasoning`。vLLM 在 `include_reasoning: false` 时仍生成 reasoning token，但不再发出 reasoning 事件，推理阶段会并入 TTFT。

## Responses：流式与非流式

流式样本按 SSE 帧重放：`data: <event json>\n\n`。事件顺序与 vLLM reasoning open / delta / done 再接文本 delta 一致。

| `type` | 字段 | vLLM bench `openai-responses` 角色 | 当前 decoder |
| --- | --- | --- | --- |
| `response.created`、`response.in_progress` | 无 delta | 结构事件，不计 TTFT/ITL | 接受，0 chars |
| `response.output_item.added` / `.done` | `item.type` 为 `reasoning` 或 `message` | 结构事件 | 接受，0 chars |
| `response.reasoning_part.added` / `.done` | `part.type=reasoning_text` | 结构事件 | 接受，0 chars |
| `response.reasoning_text.delta` | `delta` 为增量文本；空串也算 | 可观察 reasoning 输出，进入 TTFT/ITL。`delta_chars` 是增量长度。不计入 `output_chars` | 组件位 reasoning（2）。空串仍采样，`delta_chars` 为 0 |
| `response.reasoning_text.done` | `text` 为推理全文 | 终态快照，不重复累计 | 接受，不产生计时 sample |
| `response.function_call_arguments.delta` | `delta` 为参数增量；空串也算 | 可观察 tool 输出，进入 TTFT/ITL。不计入 `output_chars` | 组件位 tool（4）。空串仍采样，`delta_chars` 为 0 |
| `response.function_call_arguments.done` | 参数全文 | 终态快照，不重复累计 | 接受，不产生计时 sample |
| `response.refusal.delta` | `delta` 为拒绝文本增量 | 可观察 refusal 输出，进入 TTFT/ITL。不计入 `output_chars` | 组件位 refusal（8） |
| `response.content_part.added` / `.done` | `part.type=output_text` | 结构事件 | 接受，0 chars |
| `response.output_text.delta` | `delta` 为生成文本增量；空串也算 | 生成文本，并计入 TTFT/ITL | 组件位 content（1）。`delta_chars` 为 `delta` 的字符数，并计入 `output_chars` |
| `response.output_text.done` | `text` 为生成全文 | 结构收口 | 接受，0 chars |
| `response.completed` | `response.status` 必须为 `completed`；`response.usage` 为 token 事实 | 请求在此结束；usage 只取这里 | 映射 usage 并结束；缺终态事件则失败 |

本样本的 delta 拼起来是推理文本 `Let me think.` 与生成文本 `42`。usage 是服务计数 `input_tokens=11`、`output_tokens=8`、`total_tokens=19`、`cached_tokens=0`，与字符数独立。映射到正式 usage：`prompt_tokens`、`completion_tokens`、`total_tokens`、`cached_tokens`。显式 `0` 是已观测值。

非流式 HTTP body 就是 `ResponsesReasoningCompleted`，一次读完，没有 SSE。输出字符只累计 `output_text` 全文（这里是 `42`）。`reasoning` item 不产生输出字符。TTFT、ITL、TPOT 的 `unavailable_reason` 为 `non_streaming_response`。usage 映射与流式终态相同。

## 离线冒烟

`samples/responses-reasoning-stream.json` 是离线 golden。事件按 SSE `data: <event json>\n\n` 送进 Rust `openai-responses` decoder，不经 Python 重写解码。事件角色见上一节的表。TTFT、ITL、TPOT、E2E 的公式、单位和分母不因这次冒烟改动。

对齐 [vLLM #59489](https://github.com/vllm-project/vllm/pull/59489)（2026-10-20 合入）：`response.reasoning_text.delta` 产生 reasoning 样本，空串也算且 `delta_chars` 为 0；`response.output_text.delta` 产生 content 样本；`response.completed` 映射 `prompt_tokens` / `completion_tokens` / `total_tokens`，有 `cached_tokens` 时一并写入。`*.done` 与结构事件不另计样本或字符。流在 `finish("succeeded")` 时如果没有 `response.completed`，也没有 `response.incomplete` 终态，请求失败（decoder `Incomplete`，执行结果 `IncompleteResponse`）。

vLLM 的输出预算终态会发出 `response.completed`，嵌套 `status=incomplete`、`incomplete_details.reason=max_output_tokens`，并且不带 `error` 字段。该包装与 `response.incomplete` 加显式 `error: null` 的预算成功同口径；缺席仍记为未报告，显式 null 仍记为 False。未知 incomplete 原因、缺失终态，以及其它事件/status 矛盾仍失败。终态全文不另计输出样本。

```bash
cd perf_benchmark && cargo test -p perf-openai-responses --test protocol --locked responses_reasoning_stream_golden_smoke
uv run pytest tests/executor/test_responses_reasoning_smoke.py -q
```

`tests/executor/test_protocol_fixtures.py` 只核对样本形状和 Stage 绑定，不喂 Rust decoder。上面两条才是这条冒烟。

## Rerank

`rerank` Executor 请求路径是 `/v1/rerank`，body 为 `{model, query, documents, return_documents: false}`，另加可选 `top_n`。数据集行是 random-rerank 风格的 `query` + `documents`。`input_items` 等于 documents 长度；省略 `top_n` 时结果条数必须等于该长度。

响应是一次性 JSON。`results[].index` 唯一且小于文档数，`relevance_score` 为有限数并按降序排列。`usage.prompt_tokens` 与 `usage.total_tokens` 在为非负整数时写入正式 usage。字段缺失或 null 时该 token 事实保持未知。样本给出 `prompt_tokens=48`、`total_tokens=48`，这是服务计数，本地 query/document 文本长度只是估算。

Rerank 没有流式事件。响应模式是 `non_stream`，输出种类是 `non_text`，因此 TTFT 不可用，原因是 `non_streaming_response`。正式 usage 不写入 `completion_tokens`。
