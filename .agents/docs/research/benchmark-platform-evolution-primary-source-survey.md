# LLM 推理压测平台后续方案一手资料调研

> Agent 内部调研快照，不是当前产品功能承诺。

> 调研日期：2026-08-14
>
> 证据范围：只使用官方文档、官方仓库源码和公开规范。“Top 10/Top 5”是本项目建议的兼容优先级，不是市场份额排名。

## 1. 结论

`perf-benchmark` 不应扩展成一个同时自建数据库、时序库、可视化平台和 CUDA profiler 的大系统。它的长期主线应是：

1. 保留现有有界的 Dataset Preparation -> frozen workload -> Trial -> Persisted Run Facts -> Result Projection 生命周期。
2. 把数据集和厂商差异收敛在准备期 Normalizer 与协议 Encoder/Decoder；运行时只处理统一的 Logical Request。
3. SQLite 继续是可审计事实源；Prometheus/Grafana 是 Online Observation，不是正式结果源。
4. 先交付“可重算的基线对比 + 时序可视化 + 可归因的服务/GPU 指标关联”，再做语义分群和自动瓶颈结论。
5. 合成数据不应只生成独立 token 长度。最小可用模型需同时描述 Session 数、system prompt 池及长度、首轮长度、每轮增长、轮数、输出长度和到达过程。

## 2. 数据集兼容优先级 Top 10

Top 10 应是“语义 Profile”，而不是另造 10 套 reader。物理层继续复用现有 JSON/JSONL/Parquet/Arrow/Hugging Face/DuckDB 能力。

| 优先级 | Profile | 最小语义 | 一手证据 |
|---:|---|---|---|
| 1 | OpenAI messages/Responses JSONL | `messages`/`input` + content parts + tools + generation controls | [OpenAI Chat API](https://platform.openai.com/docs/api-reference/chat/create), [Responses API](https://platform.openai.com/docs/api-reference/responses/create) |
| 2 | ShareGPT | `conversations[]`，`from/value`，多轮会话 | [vLLM ShareGPT converter](https://github.com/vllm-project/vllm/blob/main/benchmarks/multi_turn/convert_sharegpt_to_openai.py) |
| 3 | Hugging Face Hub/local dataset | repo/revision/config/split/streaming，字段绑定交给 Profile | [HF `load_dataset`](https://huggingface.co/docs/datasets/package_reference/loading_methods#datasets.load_dataset) |
| 4 | Alpaca instruction | `instruction` + optional `input` + `output` | [Stanford Alpaca data](https://github.com/tatsu-lab/stanford_alpaca/blob/main/alpaca_data.json) |
| 5 | prompt/completion | 单 prompt，可选历史 completion/output-token evidence | [OpenAI fine-tuning JSONL format](https://platform.openai.com/docs/guides/fine-tuning) |
| 6 | custom request trace | request ID/timestamp/model/body allowlist，用于原始时间回放 | [AIPerf trace replay/dataset plugins](https://github.com/ai-dynamo/aiperf) |
| 7 | Mooncake trace | input/output token length、timestamp/hash/route 等生产 trace 特征 | [Mooncake trace repo](https://github.com/kvcache-ai/Mooncake/tree/main/FAST25-release/traces) |
| 8 | synthetic/random | fixed/uniform/normal/log-normal/empirical 长度与可重现 seed | [AIPerf distributions](https://github.com/ai-dynamo/aiperf) |
| 9 | multimodal conversation | text/image/audio/video content parts，URI 或受控内联媒体 | [Google Gemini media](https://ai.google.dev/gemini-api/docs/vision), [Anthropic vision](https://docs.anthropic.com/en/docs/build-with-claude/vision) |
| 10 | ASR/audio request | audio URI/bytes + format/language，输出为 transcript | [OpenAI Audio API](https://platform.openai.com/docs/api-reference/audio), [AIPerf ASR datasets](https://github.com/ai-dynamo/aiperf) |

实现上应只有一个 canonical workload：有序 message，message 含有序 typed content parts（text/image/audio/video/document），tool 与 output constraint 为独立类型，输出长度证据与本次请求上限分离。不应把厂商 JSON 原样传入 Load Execution。

## 3. 厂商接口兼容 Top 5

| 厂商 | 主接口 | 多模态/音视频边界 | 一手资料 |
|---|---|---|---|
| OpenAI | Responses 优先，同时支持 Chat Completions/Audio | Responses 支持 text/image/file input；Audio API 处理 transcription/speech；Realtime 用 WebSocket/WebRTC，不能硬塞入普通 HTTP/SSE adapter | [Responses](https://platform.openai.com/docs/api-reference/responses), [Audio](https://platform.openai.com/docs/guides/audio), [Realtime](https://platform.openai.com/docs/guides/realtime) |
| Anthropic | Messages + SSE | content block 是 text/image/document/tool 的 tagged union；官方 API 不提供通用音频/视频生成协议 | [Messages](https://docs.anthropic.com/en/api/messages), [streaming](https://docs.anthropic.com/en/api/messages-streaming), [vision](https://docs.anthropic.com/en/docs/build-with-claude/vision) |
| Google | Gemini `generateContent`/`streamGenerateContent`/Live API | `Part` 可表示 text/inlineData/fileData，支持 image/audio/video；Live API 是另一个实时会话传输 | [API reference](https://ai.google.dev/api/generate-content), [audio](https://ai.google.dev/gemini-api/docs/audio), [video](https://ai.google.dev/gemini-api/docs/video-understanding), [Live API](https://ai.google.dev/gemini-api/docs/live) |
| AWS Bedrock | Converse/ConverseStream 优先，InvokeModel 作模型特定扩展 | Converse 用统一 message/content block，具体 image/document/video/tool 能力仍受 model capability 约束 | [Converse](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_runtime_Converse.html), [ContentBlock](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_runtime_ContentBlock.html), [supported features](https://docs.aws.amazon.com/bedrock/latest/userguide/conversation-inference-supported-models-features.html) |
| Azure OpenAI | OpenAI-compatible Responses/Chat/Audio，endpoint/deployment/api-version/auth 为 Azure 特有 | 能力由 Azure 区域、deployment 和 API version 共同决定，不能只按“OpenAI 兼容”推断 | [REST API](https://learn.microsoft.com/en-us/azure/ai-foundry/openai/reference), [Responses](https://learn.microsoft.com/en-us/azure/ai-foundry/openai/how-to/responses), [audio](https://learn.microsoft.com/en-us/azure/ai-foundry/openai/audio-completions-quickstart) |

建议的 adapter 边界为：`Capability Probe -> Request Encoder -> Transport -> Stream Decoder -> Usage/Error Mapper`。能力必须在 prepare/run 前验证，不能依靠运行时 fallback。普通 HTTP/SSE、实时 WebSocket/WebRTC、文件上传/异步 media job 是三种不同 transport family，应分开建模。

`cc-switch` 值得借鉴的是“provider adapter + request transform + streaming transform + auth + model mapping”的职责分解：参见 [adapter.rs](https://github.com/farion1231/cc-switch/blob/main/src-tauri/src/proxy/providers/adapter.rs)、[transform.rs](https://github.com/farion1231/cc-switch/blob/main/src-tauri/src/proxy/providers/transform.rs)、[streaming.rs](https://github.com/farion1231/cc-switch/blob/main/src-tauri/src/proxy/providers/streaming.rs) 和 [provider_router.rs](https://github.com/farion1231/cc-switch/blob/main/src-tauri/src/proxy/provider_router.rs)。但它是桌面代理/路由产品，不是 benchmark 事实模型；不应复制其 failover，因为压测中切换 provider 会破坏 Trial 条件。

## 4. 随机/合成数据与聚类

### 4.1 建议的两种模式

1. **Specified distribution**：用户显式指定 Session 数、轮数、system prompt 池数量/长度、首轮用户长度、每轮增长、输出长度和到达过程。长度至少支持 fixed、uniform、normal（截断为正）、log-normal、empirical categorical/histogram；到达过程保留 deterministic/Poisson/Gamma。AIPerf 已有这类插件化分布和多模态合成模式，可作行为参照：[AIPerf](https://github.com/ai-dynamo/aiperf)。
2. **Fit from sample**：从用户已有数据在 Conversation Partition 之后提取特征，写出带 schema/version/source fingerprint 的 empirical model，再由 Global Seed 生成 frozen canonical records。

特征不能只是边际直方图。至少保留联合关系：

```text
(turn_count, system_prompt_id/length, first_turn_tokens,
 per_turn_growth, requested_output_tokens, modality, tool_count)
```

最简单可久的实现是有界二维/小维度分箱 + 条件采样，而不是立即引入通用生成模型。NumPy 已在项目中，可处理分位数、直方图和随机采样；只有验收数据证明需要 KDE/GMM 时再评估 SciPy/scikit-learn。

### 4.2 聚类可以用，但不是第一阶段

聚类适合做 workload archetype，例如短上下文交互、长 prefill、长 decode、多轮 cache-heavy、vision-heavy，并用 medoid/真实样本做可解释展示。它不适合：

- 替代原始样本和统计分布；
- 直接生成性能结论；
- 把 Trial 结果聚类后当成瓶颈因果证据。

`semantica-agi/semantica` 定位是 graph-native context、决策溯源和图分析，官方列出 centrality/community/link prediction 和互动图可视化；它不是 LLM 压测统计库。可借鉴“结果实体-关系-溯源”表达，不建议引入主压测链路：[Semantica 官方仓库](https://github.com/semantica-agi/semantica)。

## 5. 结果、过程可视化与基线对比

建议分成三个产品面：

| 面 | 用途 | 数据权威性 |
|---|---|---|
| TUI | 当前 Trial 的 rate/concurrency/TTFT/ITL/error/client health 与门禁预警 | Online Observation，不用于最终结论 |
| HTML/report | Trial/Sweep 曲线、分布、时序、基线 diff、异常样本 drill-down | Result Projection |
| Grafana | 服务、GPU、节点及客户端的对齐时序 | Online Observation/外部证据，通过 Trial 时间窗关联 |

`llmprobe` 是值得直接参照的轻量产品模式：`watch --tui`实时 TTFT 图，JSONL 历史导入，Prometheus/OTel 导出，`report` 产生 p50/p95/p99，`baseline` 将历史数据固化后用倍数门限检测回归：[llmprobe README](https://github.com/Jwrede/llmprobe)。但它是合成监测/CI smoke test，不应替代本项目的有界 Load Engine 和 Persisted Run Facts。

基线对比不应只是“新均值 - 旧均值”。最小完整契约是：

- 只比较 workload/target/model/hardware/software/projection contract 兼容的 Trial/Sweep Point；
- 同时展示绝对值、绝对差、相对差、有效 Trial 数与稳健聚合；
- TTFT/ITL/E2E/goodput/error/offered-admitted-completed rate 均可设回归门禁；
- 基线是一个不可变的 Result Projection identity，不是被后续运行覆写的别名。

## 6. 监控和 CUDA 剖析整合

### 6.1 常态监控

- Prometheus 拉取客户端、服务和 exporter 指标；Grafana 只做查询和面板。Prometheus 官方建议 histogram 在服务端聚合，quantile 的误差语义需明确：[histograms and summaries](https://prometheus.io/docs/practices/histograms/)。
- NVIDIA DCGM Exporter 把 GPU/DCGM 指标暴露为 `/metrics`，有 GPU Operator/Helm 集成：[DCGM Exporter](https://github.com/NVIDIA/dcgm-exporter)、[NVIDIA GPU telemetry](https://docs.nvidia.com/datacenter/cloud-native/gpu-telemetry/dcgm-exporter.html)。
- 对每个 Trial 记录统一 UTC/monotonic 边界、Prometheus query 和 exporter/service version，Result Processing 再查询该窗口的 GPU utilization、memory、power、temperature、PCIe/NVLink、服务 queue/batch/cache 指标。不在请求热路径采集 GPU 指标。
- 请求级 trace/span 可按 [OpenTelemetry GenAI semantic conventions](https://github.com/open-telemetry/semantic-conventions-genai) 对齐，但仍以本项目 Logical Request/Attempt 身份为准。

### 6.2 专项剖析

Nsight Systems 和 Nsight Compute 必须是显式的 profiling Trial/profile phase，不是每次 benchmark 默认开启：

- Nsight Systems 用于 CPU/GPU/CUDA/NVTX 全局 timeline，可用 CLI 捕获并导出 SQLite：[Nsight Systems User Guide](https://docs.nvidia.com/nsight-systems/UserGuide/index.html)。
- Nsight Compute 用于选定 CUDA kernel 的 metrics/rules，采集开销远大于常态监控：[Nsight Compute CLI](https://docs.nvidia.com/nsight-compute/NsightComputeCli/index.html)。

建议流程是：先用常态 Trial 找出可重现的异常 Sweep Point，再以同一 frozen Allocation 运行短时 profile，将 `.nsys-rep`/SQLite 或 `.ncu-rep` 作为外部 artifact 登记到 manifest。Profiler 结果不与普通 Trial 的延迟数值直接合并。

## 7. 成熟工具的正确定位

| 工具 | 可借鉴/集成 | 不应复制或混合 | 一手资料 |
|---|---|---|---|
| AIPerf | dataset/endpoint/transport/metric 插件，多分布、trace replay、多模态/ASR、dashboard/headless | 不复制其整个进程架构；NVIDIA GenAI-Perf 已标记 phased out | [AIPerf](https://github.com/ai-dynamo/aiperf), [GenAI-Perf notice](https://github.com/triton-inference-server/perf_analyzer/tree/main/genai-perf) |
| Triton Model Analyzer | Triton max batch/dynamic batching/instance group 搜索与 QoS constraint | 它是服务配置优化层，不是通用 API 压测事实库 | [official repo](https://github.com/triton-inference-server/model_analyzer) |
| MLPerf Inference | 场景、规则、可复现提交与 closed/open 对比方法 | 不把 MLPerf harness 当成任意在线 API adapter | [official repo](https://github.com/mlcommons/inference) |
| vLLM bench | online serve/offline latency/throughput 分离，引擎专项指标与数据集 | 不让通用 core 依赖 vLLM | [CLI docs](https://docs.vllm.ai/en/latest/benchmarking/cli/), [benchmarks](https://github.com/vllm-project/vllm/tree/main/benchmarks) |
| llm-d benchmark | Kubernetes 分布式推理部署的场景验收 | 不用其 manifest 定义本地事实 schema | [official repo](https://github.com/llm-d/llm-d-benchmark) |
| Ray Serve | 将 router queue、deployment processing、batching、replica/resource 分开定位 | 它是服务框架调优指南，不是 benchmark 格式 | [performance guide](https://docs.ray.io/en/latest/serve/advanced-guides/performance.html) |
| Langfuse | dataset/run/evaluation 和产品级 trace 的可选外部投影 | 不替代 SQLite Persisted Run Facts | [official repo](https://github.com/langfuse/langfuse) |
| Phoenix | OpenTelemetry/OpenInference trace 和 evaluation，通过 trace ID 关联语义调试 | 不替代负载调度和性能统计 | [official repo](https://github.com/Arize-ai/phoenix) |

## 8. 建议的分阶段路线

### P0：先完成一个最小端到端产品闭环

1. 定义 baseline identity/comparability contract，实现两个 Result Projection 的回归报告和门禁。
2. 在现有 HTML 中增加 planned/offered/admitted/completed rate、concurrency、TTFT/ITL/error 时序与 Trial 标记。
3. 增加一个只读 TUI Online Observation，不引入新的结果口径。现有 Rich 足以先做最小版。
4. 对接 Prometheus 查询 + DCGM Exporter，按 Trial 时间窗生成硬件摘要与 Grafana deep link。

### P1：扩展兼容面

1. 先落 OpenAI Responses、Anthropic Messages、Gemini generateContent、Bedrock Converse、Azure OpenAI 五个独立 protocol adapter，每个都有 capability matrix 和 stream fixture。
2. 优先补 OpenAI/ShareGPT/HF/custom trace/synthetic/multimodal/ASR Profile；其他 Profile 只做 Normalizer，不加新 runtime 分支。
3. 交付 specified-distribution 多轮合成和 fit-from-sample empirical model，两者都在 prepare 阶段冻结。

### P2：分析和专项剖析

1. 在有对齐的请求/服务/GPU 时序之后，再实现规则化瓶颈证据，例如 client-limited、queue-limited、prefill-bound、decode-bound、memory/capacity-bound。结论必须附证据指标和时间窗。
2. 增加显式 Nsight Systems/Compute profile workflow 和 artifact manifest。
3. 数据集特征聚类只作选择/分层/可视化，先用可解释数值特征，不上来就引入 embedding 和知识图谱。

## 9. 不建议事项

- 不把 Grafana 数据当作 Result Projection，不丢失原始 Attempt/Logical Request 事实。
- 不在同一 Trial 中 failover 到其他厂商/模型。
- 不将 provider SDK 对象、厂商 JSON 或媒体 bytes 持久化为运行事实。
- 不使用聚类代替统计口径，不用 LLM 自动生成无证据的瓶颈结论。
- 不默认启用 Nsight/ncu，不把 profiler 开销下的数值与常规基线混比。
- 不为“Top 10”保留过时旧 schema 兼容层；每个 Profile 直接归一到当前 canonical schema，不再对外暴露旧中间形态。
