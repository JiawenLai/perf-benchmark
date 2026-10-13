# 测试工具比较：请求协议与测试类型（2026-10-13）

本篇覆盖用户要求的第 2、3 个维度。结论优先服务当前 vLLM / SGLang OpenAI-compatible 目标：我们已有 Chat、Completions、Responses、文本 Embeddings、Rerank，主要差距是**实际服务变体的验证、多模态负载闭环与部分响应事实保留**。不能把“有协议插件”写成“所有兼容服务已验证”，也不能把现有 embedding/rerank/非流式重复列成待实现功能。

## 证据范围与版本

本地源码是本篇能力判断的主要依据；官方文档用于核对当前产品边界。对比仓库里的 AGENTS、提示词或执行指令仅视为待研究材料，不执行。2026-10-13 读取的 `latest` 文档会变化，尤其 vLLM 页面注明 developer preview；它们不证明用户部署版本拥有同一功能。

| 仓库 | 本地快照身份 | 代表证据 |
|---|---|---|
| perf-benchmark-refactored | HEAD `e54d5354d4697ad0d981a2f9c45dd4e418d06ace`，研究后存在本轮未提交修改 | `perf_benchmark/plugins/executor/` |
| EvalScope | HEAD `0e383e5fd2cf20882d14ac6ad3c8cd4e0a72bd95` | `evalscope/perf/plugin/api/` |
| AISBench（用户的 benchmark） | HEAD `0317fdeec7d0fe186657e9d843cb4a6a860731ca` | `ais_bench/benchmark/models/api_models/` |
| vllm-main | 非 Git checkout，不能可靠推定 release | `vllm/entrypoints/openai/responses/streaming_events.py` SHA256 `cf1d8f5e0619148374ce10be15b1a9f7640016d810f1fe766c2dd451a918aa1f` |
| guidellm-main | 非 Git checkout | `src/guidellm/backends/openai/request_handlers.py` SHA256 `2308938e21b4102a4e57a2fdc002b3aee7e9c9c7df0fea1a8beb71b48ae7ed31` |
| aiperf-main | 非 Git checkout | `src/aiperf/endpoints/openai_chat.py` SHA256 `61b913f6c7836169816998b89eb758f72710048b30a8993b33528cf4b9d9e147` |
| SGLang / NVIDIA GenAI-Perf | 本轮官方文档，无本地 checkout | 下文给出页面链接 |

本篇没有运行同行工具的真实服务压测。源码支持、协议 fixture 通过、真实模型服务通过是三种证据等级，全文分别表述。

## 跨工具能力比较

| 工具 | 请求协议 / 类型证据 | 对我们的意义与边界 |
|---|---|---|
| 我们 | 五个进程内 Rust HTTP Executor；Chat 流式/非流式、live/snapshot 多轮；Responses JSON/SSE；float 文本 Embeddings；`results[index,relevance_score]` Rerank；已有 ServeGen mm-image prepared trace | 基础类型已覆盖。协议解析严格，测量事实与资源生命周期共用 Host。ServeGen合成图片与通用图片 URL 透传不等于 WildVision/Video-MME 等真实数据集归一化和真实模型验收 |
| EvalScope | OpenAI Chat/Completions、Responses、Embedding、Rerank API 插件；另有 DashScope、Custom API 插件 | 请求形状容忍范围更宽，Completions 可直接发送 token IDs；有结构化请求模板。但不应复制异常后返回 `None`、默认 token `0`、隐式文本 token 估算等语义到正式事实链 |
| vLLM bench serve | 本地 `ASYNC_REQUEST_FUNCS` 注册 Chat/Completions、Audio、文本/Chat/CLIP/VLM2Vec/Infinity Embeddings、Pooling、Rerank | 紧贴 vLLM 变体，适合作为请求 fixture 来源。必须区分服务能力与 benchmark 能力：本地 Chat/Completions 基准函数直接构造 `stream=True`；这不能证明基准非流式模式已经完整实现 |
| GuideLLM | HTTP 注册 Completions、Chat、Responses、Embeddings、Audio transcriptions/translations、`/pooling`；有 OpenAI WebSocket、vLLM Python backend；Chat 支持 image/video/audio content、多轮与 tool response 注入 | 端点能力与多轮场景连接更完整。但本地默认 HTTP `request_format` 没有 rerank；WebSocket 属另一传输生命周期，不能通过换 HTTP URL 获得支持 |
| AIPerf | Chat/Completions/Responses、OpenAI/NIM/Chat Embeddings、Cohere/NIM/HF-TEI Rankings；Anthropic、HuggingFace generate、raw/template；Audio transcription、Image generation/edit、Video generation | 类型广度最值得借鉴，尤其请求编码、响应结构、输入/输出模态分开。其动态 plugin manifest 与本项目显式八 Stage 注册约束不同，只借鉴端点策略 |
| AISBench | 本地 API wrapper 覆盖 vLLM Chat/Completions、MindIE stream、TGI、Triton；独立 VL 本地模型与图像/视频数据集能力；Chat 流式和非流式响应解析均存在 | Ascend/MindIE/Triton 原生服务覆盖是明显差距。此轮证据未建立其服务端 embedding/rerank 适配，不把离线模型内部 embedding 层混写成对应服务压测能力 |
| NVIDIA GenAI-Perf / Triton Perf Analyzer | 官方参数支持 endpoint type、文本 embedding/rankings batch size、动态 gRPC method | 对 NVIDIA/Triton 原生部署和二进制传输有价值。当前用户优先 OpenAI-compatible，暂不增加 gRPC 依赖或 transport 框架 |

关键源码证据：

- EvalScope：[OpenAI 请求构造](/Users/zcw/Desktop/workspace/evalscope/evalscope/perf/plugin/api/openai_api.py:36)、[token-ID 路径](/Users/zcw/Desktop/workspace/evalscope/evalscope/perf/plugin/api/openai_api.py:87)、[Responses](/Users/zcw/Desktop/workspace/evalscope/evalscope/perf/plugin/api/openai_responses_api.py:22)、[Embedding](/Users/zcw/Desktop/workspace/evalscope/evalscope/perf/plugin/api/openai_embedding_api.py:19)、[Rerank](/Users/zcw/Desktop/workspace/evalscope/evalscope/perf/plugin/api/openai_rerank_api.py:18)。
- vLLM：[benchmark backend 列表](/Users/zcw/Desktop/workspace/vllm-main/vllm/benchmarks/lib/endpoint_request_func.py:873)、[Chat 请求构造](/Users/zcw/Desktop/workspace/vllm-main/vllm/benchmarks/lib/endpoint_request_func.py:342)、[Audio multipart](/Users/zcw/Desktop/workspace/vllm-main/vllm/benchmarks/lib/endpoint_request_func.py:438)。
- GuideLLM：[HTTP 协议选择](/Users/zcw/Desktop/workspace/guidellm-main/src/guidellm/schemas/backends/openai_http.py:46)、[Chat 多媒体编码](/Users/zcw/Desktop/workspace/guidellm-main/src/guidellm/backends/openai/request_handlers.py:781)、[Audio multipart 且拒绝多轮](/Users/zcw/Desktop/workspace/guidellm-main/src/guidellm/backends/openai/request_handlers.py:1301)、[Responses tool outputs](/Users/zcw/Desktop/workspace/guidellm-main/src/guidellm/backends/openai/request_handlers.py:1750)、[Embedding handler](/Users/zcw/Desktop/workspace/guidellm-main/src/guidellm/backends/openai/request_handlers.py:2335)。
- AIPerf：[Chat 支持多模态输入](/Users/zcw/Desktop/workspace/aiperf-main/src/aiperf/endpoints/openai_chat.py:39)、[多轮 tool call 重组](/Users/zcw/Desktop/workspace/aiperf-main/src/aiperf/endpoints/openai_chat.py:362)、[实际端点注册表](/Users/zcw/Desktop/workspace/aiperf-main/src/aiperf/plugin/plugins.yaml:222)。
- AISBench：[Chat 流式/非流式](/Users/zcw/Desktop/workspace/benchmark/ais_bench/benchmark/models/api_models/vllm_custom_api_chat.py:95)、[Triton generate/generate_stream](/Users/zcw/Desktop/workspace/benchmark/ais_bench/benchmark/models/api_models/triton_api.py:73)、[本地 HF 图像/视频](/Users/zcw/Desktop/workspace/benchmark/ais_bench/benchmark/models/local_models/huggingface_vl.py:177)。
- 其他官方来源：[vLLM Online Serving](https://docs.vllm.ai/en/latest/serving/online_serving/)、[SGLang Chat/Completions](https://docs.sglang.io/docs/basic_usage/openai_api_completions.md)、[SGLang Vision](https://docs.sglang.io/docs/basic_usage/openai_api_vision.md)、[SGLang Embeddings](https://docs.sglang.io/docs/basic_usage/openai_api_embeddings.md)、[GenAI-Perf](https://docs.nvidia.com/deeplearning/triton-inference-server/user-guide/docs/perf_analyzer/genai-perf/README.html)。

## 当前已有能力与真实边界

### Chat、非流式、多轮、tool calling

我们的 Chat 配置明确接受 `stream`，输出预算来自 Turn 或 Executor，流式自动请求 `include_usage`。公共请求 Host 保留 Rust transport 取得 bytes 的时刻，随后解析不会进入 TTFT/E2E 测量。Chat Rust decoder 能重组 `tool_calls`、`function_call`、reasoning 并为非最终 live Turn 保留 assistant continuation。它是协议与会话回放能力；没有实际调用外部工具的 agent runner。不能把“工具调用负载可压测”写成“自动执行工具工作流”。

证据：[Chat 设置](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/perf_benchmark/plugins/executor/openai_chat/__init__.py:17)、[stream 与输出预算](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/perf_benchmark/plugins/executor/openai_chat/request.py:28)、[tool continuation](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/perf_benchmark/plugins/executor/openai_chat/rust/src/decoder.rs:155)、[测量契约](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/docs/plugin-runtime.md:143)。

我们强制 `max_tokens`，并拒绝 `max_completion_tokens`；本地 vLLM 基准的 Chat 请求已经改用 `max_completion_tokens`。vLLM/SGLang 当前仍接受 `max_tokens` 的场景并不因此失去压测能力，但字段限制是面对要求新字段的网关/模型的真实边界。若后续补齐，应把“内部唯一输出预算”与“具体协议字段”分开，保持固定输出、自然输出、指纹和 Trial 合并校验，不允许同时发送两个预算字段，也不进行请求失败后的协议重试猜测。

### Responses

当前接收文本、refusal、reasoning、function call，并把 `input_tokens/output_tokens` 映射到共用 token usage。没有以 server-side `previous_response_id` 实现多轮状态持有。工具输出、音频输出、图像生成输出等专用事件不能仅靠加 `unknown => ignore` 解决；必须明确输出模态与指标 availability。

已经确认并补齐一处 vLLM 源码不兼容：本地 vLLM `emit_reasoning_delta_events` / `emit_reasoning_done_events` 及 simple 路径发送 `response.reasoning_part.added/done`，我们原白名单漏掉它们，合法流会得到 Protocol error。本轮将两种明确结构事件纳入白名单，仍返回 `(0, false)`，不把结构通知当 token、文本或完成条件，未知事件继续失败。

证据：[vLLM added](/Users/zcw/Desktop/workspace/vllm-main/vllm/entrypoints/openai/responses/streaming_events.py:223)、[vLLM done](/Users/zcw/Desktop/workspace/vllm-main/vllm/entrypoints/openai/responses/streaming_events.py:460)、[vLLM simple 序列](/Users/zcw/Desktop/workspace/vllm-main/vllm/entrypoints/openai/responses/streaming_events.py:929)、[我们的显式事件策略](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/perf_benchmark/plugins/executor/openai_responses/rust/src/decoder.rs:121)。

本轮 focused 验证：`cd perf_benchmark && cargo test -p perf-openai-responses --locked`，5 passed、0 failed、无 warning。新增测试按本地 vLLM reasoning open/delta/done 的六事件顺序发送，再发送文本与 completed usage，验证只有文本增加 chars、usage 完整保留。它验证 decoder 合约；没有替代真实模型服务 E2E。

### Embeddings、Rerank

文本 Embeddings 不是未实现：目前固定 float，按 input_items 校验返回数量、索引唯一性、维度一致、数值 finite，保留服务返回的 input/total usage。支持额外 dimensions，但不支持 `encoding_format=base64` 或多模态 embedding payload。SGLang 官方将 base64 作为减少 JSON 向量传输体积的方法；这一选项能显著改变响应字节量，未来比较应把 encoding_format 固定并登记，不能把 float/base64 的结果当同条件。[我们的请求策略](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/perf_benchmark/plugins/executor/openai_embeddings/__init__.py:9)、[向量校验](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/perf_benchmark/plugins/executor/openai_embeddings/rust/src/decoder.rs:31)、[SGLang 官方 Embeddings](https://docs.sglang.io/docs/basic_usage/openai_api_embeddings.md)。

Rerank 目前构造 query/documents/model/return_documents，校验 top_n、结果条数、唯一索引、finite 与降序 score。它不是标准 OpenAI API；应准确称为 Cohere/Jina/vLLM 风格 `/v1/rerank`，不能据插件名推定所有提供者响应等价。本地 vLLM `RerankResponse` 明确返回 prompt_tokens/total_tokens，我们原 decoder 只读 results/error，导致真实服务 usage 被丢弃。本轮已增加 typed 可选 usage，并将显式非负 prompt_tokens/total_tokens 交给原正式事实链；缺失/null仍未知，非法类型与负数使请求失败，不新增 completion_tokens，也不从文本推测服务 token。

证据：[Rerank 请求](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/perf_benchmark/plugins/executor/rerank/__init__.py:32)、[本轮响应 usage 解析](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/perf_benchmark/plugins/executor/rerank/rust/src/decoder.rs:25)、[vLLM usage 契约](/Users/zcw/Desktop/workspace/vllm-main/vllm/entrypoints/pooling/scoring/protocol.py:160)。

Focused 验证：`cargo test -p perf-rerank -p perf-openai-responses --locked`，Rerank 4 tests + Responses 5 tests 均通过，无 warning。Python `tests/executor/test_business_protocols.py` 增加实际 aiohttp HTTP fixture，覆盖完整/partial/zero/null/缺失语义及负数、浮点、布尔、字符串错误；重建 `_native` 后的 Python 与全仓库检查由主任务统一执行，最终结果以主任务报告为准。

### 图像、视频、音频

必须分开“payload 可以发送”与“可重复、可追溯的多模态压测产品能力”。`openai-messages` normalization 已完整保留 message objects，Chat 的 JSON message parts 可以承载用户已准备好的媒体 URL/dataURL。另有 ServeGen mm-image prepared trace：其独立 normalization 接收显式 input_tokens，并保留 target_image_tokens 与 processor_image_tokens 的不同来源，不能把这个已有闭环写成完全缺失。但目前未建立 WildVision-Bench/Video-MME 等真实图像/视频数据集的来源专用 normalization 与服务验收证据，公共 `message_profile` 仍只统计文本 parts。进一步差距包括来源媒体加载到 BlobStore、媒体数量/尺寸/帧数/时长画像、完整估算来源，以及固定 revision/config/split 和真实服务验证。

已确认并在本轮补齐通用路径的估算风险：原 `openai-messages` 在没有逐 message token_count 时，把整个 request 序列化 JSON 交给 tokenizer；带 image dataURL 时会把 base64 字符串也当文本估算，错误影响 TokenLengthSelector 和负载画像。当前 TokenValue 与 preparation Arrow 的 estimated_input_tokens 都要求已知整数，不能通过设0伪造unknown。本轮采用最小严格合同：非文本 content parts 必须提供完整记录级 input_tokens 或 usage.prompt_tokens，优先使用后者；非法声明和缺失在 normalization 准备时失败，有效声明直接入 TurnDraft，完全跳过 JSON/base64 文本 token 估算。逐message token_count不自动充当完整多模态总数。声明数量仍是离线数据集事实，正式请求token真值仍来自服务 usage。

Focused 验证：`uv run --no-sync pytest tests/normalization tests/selector tests/pipeline/test_streaming.py -q`，77 passed、无 warning。新增三种媒体part与两类声明来源的行为测试，禁止media正文进入JSON文本估算/Tokenizer；验证缺失与非法声明失败、usage优先、正文关键字段保持、TokenLengthSelector按10/30声明筛选，以及text-part snapshot真实tokenizer估算。既有文本/live、ServeGen图片fixture保持通过。

图像第一步可沿既有 Chat HTTP JSON 路径，做一个来源专用 normalization，准备阶段处理本地图片并写入 BlobStore，服务接受 `image_url` 后输出正常文本。token 真值仍来自服务 usage；模型未报告媒体 token breakdown 就标未知。视频随后单独闭环：服务接收整段 video URL、帧数组、逐帧 image parts 是不同协议事实，不能用一个泛化媒体转换器静默替换。音频再区分 Chat input_audio 与 `/v1/audio/transcriptions` multipart；后者需要显式编码和资源释放契约。输出图片/音频/视频属于另一类生成服务与指标体系。

证据：[message objects 透传](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/perf_benchmark/plugins/normalization/openai_messages/__init__.py:53)、[非文本显式计数合同](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/perf_benchmark/plugins/normalization/openai_messages/__init__.py:76)、[当前只统计文本画像](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/perf_benchmark/pipeline/contracts/normalization.py:315)、[ServeGen mm-image既有测试](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/tests/normalization/test_prepared_traces.py:32)、[GuideLLM 分别编码媒体 parts](/Users/zcw/Desktop/workspace/guidellm-main/src/guidellm/backends/openai/request_handlers.py:781)、[vLLM Audio multipart](/Users/zcw/Desktop/workspace/vllm-main/vllm/benchmarks/lib/endpoint_request_func.py:438)、[SGLang Vision 示例](https://docs.sglang.io/docs/basic_usage/openai_api_vision.md)。

## 补齐顺序与验收

| 优先级 | 最小完整交付 | 为什么现在做 | 必需验收 |
|---|---|---|---|
| P0，本轮 | Responses vLLM reasoning_part 明确事件支持 | 已证实正常响应会失败 | 本地 vLLM 顺序 fixture；未知事件仍拒绝；原 token/计时语义不变 |
| P0，本轮 | Rerank 正式 input/total usage 保留 | 服务事实被丢弃，违反准确性优先 | Rust 协议校验；真实本地 HTTP fixture；usage 缺失/null仍未知，负值/非法类型失败 |
| P0，本轮 | 通用openai-messages非文本parts显式完整token声明 | 原base64 JSON估算会错误影响Selector | 缺失/非法声明准备失败；不生成占位0；不向Tokenizer传媒体正文；文本/live与ServeGen计数回归 |
| P0，验证 | 五种既有协议的 vLLM/SGLang 真实矩阵 | 有实现与已验证不能混同 | 记录服务版本/模型/配置/数据集；Chat stream/nonstream、usage缺失、reasoning、tool-only、断流、取消；Embedding batch/dimensions；Rerank top_n |
| P1 | 图片单一来源 normalization 到 Chat 的端到端闭环 | 当前真实负载准备落后于 GuideLLM/AIPerf | 固定数据源、正文只由 BlobStore持有、媒体画像、server usage、同负载尾延迟/内存/CPU证据 |
| P1 | Embedding base64 响应路径 | 可比较服务端编码/带宽开销 | 明确格式、解码长度与finite/维度校验、同条件float/base64对照；不以字节数推token |
| P1/P2 | Chat 输出预算协议字段明确选择 | 覆盖要求 max_completion_tokens 的模型/网关 | 单一内预算、单一wire字段；不加自动fallback；固定/自然输出与fingerprint测试 |
| P2 | 视频源专用 normalization、Chat input_audio、Audio multipart | 模态与传输合同不同，需逐个闭环 | 服务端真实格式、媒体资源释放、没有token真值时availability、实际客户端成本 |
| P2 | Chat/CLIP/VLM2Vec Embeddings、`/score`/`/pooling` | 是 vLLM 测试类型的进一步差距 | 独立 Executor/Normalization；request item与文档/向量数量定义清晰；响应不伪装成文本 |
| 按需求 | Anthropic、DashScope、MindIE/TGI、Triton/gRPC、Realtime WS、图像/视频生成 | 同行有广覆盖，当前用户优先OpenAI-compatible | 各自完整Plugin和Host契约；无兼容wrapper、协议猜测或统一字典fallback |

每个新类型先完成 `Loader -> 来源专用 Normalization -> 现有或独立 Executor -> MeasurementFact -> Metrics -> SQLite -> ResultReader` 的最小闭环。能力声明随真实服务验证逐项升级，不先建一个通吃所有媒体、SDK和协议的抽象框架。

## TypeSafe：放在离线语义辅助，不替代协议与正式事实

按 TypeSafe live building guide，已知规则、计算、精确查找和执行仍由代码控制；模型提供窄的语义判断。可用在离线导入助手中：给出已有候选字段和样本，判断哪个字段是用户问题/录制回复/图片路径/视频路径；判断一段数据究竟是 Chat transcript、Embedding batch 还是 Rerank query-documents，然后输出用户可核对的 typed plan，交给确定性 normalization。

这能减少对任意来源字段名猜测的脆弱代码，但不应进入 SSE framing、响应终态、usage校验、token公式或压测热路径。低置信度/no-match 保留为需确认数据；typed answer 不代表事实正确。当前没有增加 TypeSafe 依赖或服务调用。[TypeSafe building guide](https://docs.typesafe.ai/concepts/how-to-build-with-system-one.md)、[Choice](https://docs.typesafe.ai/primitives/choice.md)。
