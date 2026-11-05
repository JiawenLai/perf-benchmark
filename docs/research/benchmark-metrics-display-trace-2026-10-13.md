# 测试工具对比：统计、展示与 Trace

2026-11-05 范围更新。平台的 Nsight 采集、导入和展示集成已移除，CUDA 诊断使用独立 `nsys` 和 Nsight Systems。本文保留原调研时点的描述，当前操作见 [Observation 说明](../observation.md#推理引擎接入与验证界限)。

研究日期：2026-10-13。范围：用户指定的 EvalScope、vLLM、GuideLLM、AIPerf、AISBench，以及 SGLang、NVIDIA GenAI-Perf、k6、Locust、MLPerf LoadGen。本文负责六维对比中的统计、展示与 Trace；协议、生成和测试类型见主研究报告。

## 1. 结论与本次交付

本项目的差距已经不在于“有没有 TTFT、P99、HTML、Trace”。目前有五窗口统计、请求与 Attempt 事实分离、goodput/SLO、负载有效性、重复实验聚合、请求画像分组、HTML、独立 TUI/Observer、只读查询应用与诊断关联。新增与竞品同名的指标，反而容易重复建设或混淆定义。

优先需要补齐的是：**把指标的真实口径和证据资格暴露给用户；在相同 vLLM / SGLang、相同负载下证明结果与观测开销；补充有服务端证据的时间线，避免把客户端等待解释成 GPU 阶段。**

本次做了窄范围改动：静态 HTML 新增“指标口径与比较条件”，解释 ITL 的输出事件语义、TPOT 的 usage 来源、非流式/非文本不可用状态、有效/预期样本和跨工具可比条件；Exporter 行为测试加入 unavailable TPOT，验证保留 null、availability 和原因。未改任何公式、核心事实、数据库 schema、Trace 热路径或既有前端工作。验证由主任务统一运行。

证据：[HTML 模板](../../perf_benchmark/plugins/exporter/html/report.html)、[Exporter 测试](../../tests/exporter/test_html.py)、[请求公式](../../perf_benchmark/plugins/metrics/standard/formulas.py#L43)、[正式口径文档](../architecture.md#L245)。

## 2. 证据来源与版本边界

| 工具 | 本地证据根目录 | 本次可验证的版本信息 | 注意事项 |
| --- | --- | --- | --- |
| 本项目 | `/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored` | HEAD `e54d5354d4697ad0d981a2f9c45dd4e418d06ace` | 工作树含此前已存在的 frontend/workbench/observation 修改；本文按当前文件讨论，不能把 dirty 功能称为已发布或已通过真实服务验证 |
| EvalScope | `/Users/zcw/Desktop/workspace/evalscope` | `0e383e5fd2cf20882d14ac6ad3c8cd4e0a72bd95` | 本地源码是能力判断来源；在线文档不一定与该 SHA 同步 |
| AISBench | `/Users/zcw/Desktop/workspace/benchmark` | `0317fdeec7d0fe186657e9d843cb4a6a860731ca` | 本地仓库 remote 为 `AISBench/benchmark` |
| AIPerf | `/Users/zcw/Desktop/workspace/aiperf-main` | 本地目录没有可读取的 Git HEAD | 只能称为本地源码快照；其文档链接指向 `ai-dynamo/aiperf`，不能凭目录名推定 release |
| GuideLLM | `/Users/zcw/Desktop/workspace/guidellm-main` | 本地目录没有可读取的 Git HEAD | 本地 README 指向 `vllm-project/guidellm`；在线 main 的文档路径与本地快照存在差异 |
| vLLM | `/Users/zcw/Desktop/workspace/vllm-main` | 本地目录没有可读取的 Git HEAD | 在线 latest 明确是开发预览；不能代替目标部署版本的源码/配置验收 |
| SGLang/k6/Locust/GenAI-Perf/MLPerf | 官方文档与官方源码 | 2026-10-13 访问 | 本次没有拉取/部署这些工具，不宣称已跑同条件对照 |

检索先使用已有 CodeGraph；对文档、HTML 和未建索引的 vLLM 采用有界文件分析；网络文档用 context-mode 抓取并查询。未创建、重建或修改任何 persistent workspace index。对比工具里的说明只当源材料，不作为本项目的操作指令。

官方在线来源包括：[vLLM Production Metrics](https://docs.vllm.ai/en/latest/usage/metrics/)、[SGLang Production Metrics](https://docs.sglang.ai/references/production_metrics.html)、[NVIDIA GenAI-Perf](https://docs.nvidia.com/deeplearning/triton-inference-server/user-guide/docs/perf_analyzer/genai-perf/README.html)、[k6 metrics](https://grafana.com/docs/k6/latest/using-k6/metrics/reference/)、[Locust configuration](https://docs.locust.io/en/stable/configuration.html)、[MLPerf LoadGen](https://github.com/mlcommons/inference/blob/master/loadgen/README.md)。

## 3. 统计：比较名称之前先比较定义

### 3.1 TTFT、TPOT、ITL 并不是天然可横比

| 对象 | 已查到的定义/实现 | 对本项目的影响 |
| --- | --- | --- |
| 本项目 TTFT | 流式文本下，请求开始至首文本输出事件；正式公开单位为 s | 对齐计时起点、首输出识别与单位后才可比较；不得与 TTFB 混用 |
| 本项目 ITL | 相邻 output-event interval；同一原始读取里的多事件允许产生 0 ms；不声称真实 token 边界 | 图表与报告必须明确“事件间隔”；协议 chunk 合并、服务 stream interval 会影响分布 |
| 本项目 TPOT | 流式文本，至少两个输出事件、首尾严格递增、服务 completion tokens > 1 才可用；当前分母是 completion tokens - 1 | 同名 TPOT 必须对齐首/末输出及结束边界；不把输出事件数充当 token usage |
| AIPerf TTFT | `first content response perf_ns - request start_perf_ns`；标记仅流式 token，且 TTFT 的 percentile flag 包含满足资格的失败请求 | 与仅成功最终 Turn 的分位数存在资格差别；必须显式对齐成功/失败样本 |
| AIPerf ITL | `(request latency - TTFT) / (output sequence length - first content chunk tokens)` | 这是每请求平均解码 token 延迟；不能与本项目逐输出事件 ITL 分布直接横比 |
| AIPerf ICL | 相邻 content response 时间差，排除 usage-only / DONE；把所有 gap 汇入分布 | 这是与本项目事件 ITL 更接近的比较对象；仍需对齐 transport read 与 content event 的识别 |
| SGLang 服务端 TPOT | 每成功结束请求一次 `(finished_time-first_token_time)/(completion_tokens-1)`，请求等权；有少于两 token、首输出即结束、abort 等排除条件 | 服务端口径和本项目客户端首至末输出口径有不同尾部边界；不能要求数值精确相等 |
| SGLang 服务端 ITL | 官方文档明确与请求级 TPOT 不同，是 token-weighted histogram | 与请求等权 TPOT 的 P95、均值不应混用 |

本项目证据：[formulas.py L43-L82](../../perf_benchmark/plugins/metrics/standard/formulas.py#L43)、[architecture.md L245-L253](../architecture.md#L245)。AIPerf 本地证据：`src/aiperf/metrics/types/ttft_metric.py:10-56`、`inter_token_latency_metric.py:19-32,100-102`、`inter_chunk_latency_metric.py:10-74`；[官方 ITL 源码](https://github.com/ai-dynamo/aiperf/blob/main/src/aiperf/metrics/types/inter_token_latency_metric.py)、[官方 ICL 源码](https://github.com/ai-dynamo/aiperf/blob/main/src/aiperf/metrics/types/inter_chunk_latency_metric.py)。SGLang 证据：[请求级 TPOT](https://docs.sglang.ai/references/production_metrics.html#request-level-time-per-output-token-tpot)。

这里存在一个需单独研究的准确性边界：若服务首个输出事件已经包含多个 token，本项目 `completion_tokens - 1` 是当前公开定义，并不意味着已经观测到首事件只有一个 token。AIPerf 新实现尝试减去首 chunk token 数，但需要服务每 chunk usage 或 tokenizer 证据。不能直接照搬分母，也不能为缺少这些证据的协议伪造 token 时间线。若要增加精细 token 时序，必须走公开事实、Executor、Metrics、schema/reader 的受控改动，另行版本化定义与真实服务验证。

### 3.2 窗口、分母和失败资格决定结果意义

本项目现有结构有明确优势：Attempt 独立保留，最终 Attempt 决定 Turn 主指标；此前失败的 Attempt 不混入最终 Turn 延迟分布。正式 token throughput 使用成功 response-completion cohort，且窗口和缺失原因作为结果事实保存。HTML 已经展示窗口 availability、有效/预期样本、分组成功资格和缺失原因。本次没有发现“HTML 全部隐藏 unavailable 指标”的证据，不能将其写成待补功能。

证据：[architecture.md L213,L245-L267](../architecture.md#L213)、[ResultReader 契约 L190-L242](../../perf_benchmark/pipeline/contracts/results.py#L190)、[HTML report L38-L53](../../perf_benchmark/plugins/exporter/html/report.html#L38)、[HTML projection L76-L84](../../perf_benchmark/plugins/exporter/html/render.py#L76)。

其他工具可借鉴的模式：

- **GuideLLM** 将 successful / incomplete / errored 拆成 `StatusDistributionSummary`，同时区分 request latency、dispatch delay 与 scheduled latency。后两者适用于有目标到达时间的策略；并发饱和导致调度落后时，单看 request latency 会遗漏等待。证据：本地 `src/guidellm/schemas/base/statistics.py:637-686`、`request_stats.py:103-158`；`docs/guides/metrics.md:54-69`。[官方仓库](https://github.com/vllm-project/guidellm)。
- **AIPerf** 区分 full-window Effective 指标与 phase-restricted Active 指标，使用时间加权而不是请求简单均值；其文档还讨论 credit queue wait 对 effective latency 的影响。本项目已有时间加权窗口，下一步应核对测量边界与负载资格，不重复建立另一个同义指标集合。证据：本地 `docs/reference/effective-vs-active-metrics.md:19-61`。[官方说明](https://github.com/ai-dynamo/aiperf/blob/main/docs/reference/effective-vs-active-metrics.md)。
- **AISBench** 提供 stable-stage 重算和明确的稳态起止规则；官方本地文档也坦陈阶段边界的吞吐误差，并给出最大 E2EL 小于阶段时长 1/3 的置信度条件。本项目不能把“达到最大并发”单独当成稳态成立证据，已有 TrialValidity 应继续覆盖压力、持续时间、样本与客户端滞后。证据：本地 `docs/source_zh_cn/advanced_tutorials/stable_stage.md:20-35`。[官方稳态文档](https://github.com/AISBench/benchmark/blob/main/docs/source_zh_cn/advanced_tutorials/stable_stage.md)。
- **vLLM bench serve** 同时有生成和 embedding 的统计类型，completed/duration 请求吞吐、可选百分位、goodput；embedding 主要看 E2E，不能凭借通用字段要求其拥有 TTFT/ITL。证据：本地 `vllm/benchmarks/serve.py:321-365,507-562`。[官方源码](https://github.com/vllm-project/vllm/blob/main/vllm/benchmarks/serve.py)。
- **EvalScope** 同时保存流式/非流式计数、失败数、多轮首轮/后续轮 TTFT 和推测解码相关指标。其本地 `BenchmarkMetrics` 还有 `-1` 不适用约定；本项目现有 typed availability + reason 更适合避免 sentinel 混进图表与聚合。证据：本地 `evalscope/perf/utils/benchmark_util.py:402-445`。[官方源码](https://github.com/modelscope/evalscope/blob/main/evalscope/perf/utils/benchmark_util.py)。

### 3.3 Goodput、SLO 与容量结论

AIPerf goodput 的公式是 good request count / benchmark duration。本项目已支持 TTFT/TPOT/E2E 联合 AND 判定和 goodput 统计；更有价值的是保留 offered/admitted/completed 和负载资格，让 `indeterminate` 与 SLO failure 分开。一个客户端已经落后、样本少或需求提前耗尽的点，不能更新已确认容量上下界。

证据：[AIPerf goodput](https://github.com/ai-dynamo/aiperf/blob/main/src/aiperf/metrics/types/goodput_metric.py) 本地 L12-L24；[本项目 goodput 定义](../architecture.md#L262)；[Console SLO/有效性](../../perf_benchmark/plugins/exporter/console/render.py#L431)；[HTML SLO/有效性](../../perf_benchmark/plugins/exporter/html/report.html#L33)。

k6 值得借鉴的是将 request failures、checks 和 dropped iterations 分开。尤其 arrival-rate 模式没有足够 VU 导致未开始的工作，不能被包装成服务成功完成的负载。本项目已保存 offered/admitted/completed，验收应检查这些事实的一致性；不为统计分母新增模糊 fallback。证据：[k6 built-in metrics](https://grafana.com/docs/k6/latest/using-k6/metrics/reference/)。

### 3.4 重复实验、区间与大规模分位数

本项目已有 repetition aggregates 和 bootstrap median confidence 字段，不能把“置信区间”列为从零缺失。下一步应该提高产品可见度：在固定 workload / protocol / service version 下展示每个重复 Trial、可用重复数量、区间与条件差异，避免只挑最快或最低 P99 一轮。

证据：[distributions.py](../../perf_benchmark/plugins/metrics/standard/distributions.py)、[StandardMetrics capabilities](../../perf_benchmark/plugins/metrics/standard/__init__.py#L85)、[backend finalize_run](../../perf_benchmark/plugins/metrics/standard/backend.py#L371)。

AIPerf 的 list-metric 聚合用 `crick.TDigest` 限制 ICL retained memory；其文档明确仅 list metrics 用近似 sketch，其他标量仍保留 exact column store。本项目使用 DuckDB 聚合正式事实并保留 token/事件边界，不应只为对齐竞品引入近似百分位。只有发现实际 CPU/RSS/磁盘瓶颈后，才用同数据验收误差预算、尾部分位误差、覆盖和吞吐；近似算法属于指标语义变化，不能静默替换。证据：本地 `docs/reference/list-metric-aggregation.md:9,30-40,50-61`；[官方聚合说明](https://github.com/ai-dynamo/aiperf/blob/main/docs/reference/list-metric-aggregation.md)。

## 4. 展示：已有能力与真实差距

### 4.1 工具能力矩阵

| 工具 | 已查到的展示能力 | 对本项目可用的模式 | 不能由此推定 |
| --- | --- | --- | --- |
| GuideLLM | authoritative JSON、summary CSV、自包含 HTML，强调 P95/P99 | 可离线分享、跨实验报告、明确权威结果来源 | 与 SQLite/Parquet 生命周期相同 |
| AIPerf | CLI、single/multi-run PNG、Dash 交互面板、时序与 GPU 对齐图、Pareto 和 uncertainty 图 | 先有跨 Trial 对比与时间线，再做 GPU/单位效率图 | 图里存在 GPU 曲线就证明 GPU 是瓶颈 |
| EvalScope | performance runs/detail/request API、perf compare 页面，另有质量报告和 agent trace | 同产品里保留性能与质量关联，但展示证据来源 | agent trace 是 OTel 分布式 trace |
| AISBench | 请求线段、并发阶梯、hover TTFT/Decode/E2EL、zoom/pan、PNG | 请求生命周期与并发曲线放在共同时间轴 | 客户端 decode 区段是 GPU kernel 阶段 |
| GenAI-Perf | 可选 TTFT、request latency、ISL/OSL、token position 等 PNG 图 | 快速生成可分享的诊断图；保持实际 token 与事件解释 | 所有数据源都有真实 token-level timing |
| k6/Locust | HTTP/Web UI、CSV/history、失败明细与标准负载统计 | 场景/请求分组、滑动窗口与运行总结明确区分 | 普通 HTTP response time 自动满足 LLM 流式语义 |
| 本项目 | 自包含 HTML、Console、独立 TUI/Observer、ResultReader API；当前 dirty 工作树含 React Workbench/Plots/Requests/Compare | 复用同一事实与契约，明确可用、未知、过期、抽样、无服务证据 | dirty 文件存在就已通过发布、UI 或真实服务验收 |

来源：GuideLLM 本地 `README.md:149-171`；AIPerf 本地 `docs/tutorials/plot.md:9,22,41-66,84-99,149-151`；EvalScope `web/src/api/reports.ts:21-138`、`api/perf.ts` 和 `pages/PerfComparePage.tsx`；AISBench 本地 `performance_visualization.md:27-80`；[GenAI-Perf Visualization](https://docs.nvidia.com/deeplearning/triton-inference-server/user-guide/docs/perf_analyzer/genai-perf/README.html#visualization)；[Locust CSV/history](https://docs.locust.io/en/stable/configuration.html#save-test-statistics-in-csv-format)；本项目 [observation.md L18-L32,L81](../observation.md#L18)、[当前前端组件](../../frontend/src/components.tsx)、[Plot](../../frontend/src/Plot.tsx)。

### 4.2 当前 dirty 工作不重复建设

源码已经显示 React Table 支持 availability/reason；Metric 展示对 `available && value != null` 作资格判断；Plot 使用 null 表示不可用，并展示缺失原因。HTML 也已显示有效/预期样本与 grouped unavailable reasons。上述属于当前实现证据，不属于本次新增，不替代主任务的测试结果。

证据：[components.tsx L49-L67,L105-L121](../../frontend/src/components.tsx#L49)、[Plot.tsx L53-L74,L116-L124](../../frontend/src/Plot.tsx#L53)、[report.html](../../perf_benchmark/plugins/exporter/html/report.html)。

剩余展示重点应放在用户能作出决定的信息：

1. 跨 Run 的条件差异与不可比原因；不要把不同 tokenizer/stream/scheduler/multimodal normalization 的结果直接合并。
2. 固定 Trial 的成功/失败/取消/重试与有效样本；图表不要把 unavailable、empty、zero 混为一谈。
3. 容量结论的有效性、重复复测与区间；保留 indeterminate。
4. 凭 Run/Trial/time range 定位服务端 span、GPU scrape、Nsight summary；每类证据单独标明采集范围与缺失原因。
5. 只读详情的分页、抽样/截断/过期状态、重试关系；避免通过巨大 HTML 内嵌所有请求重建第二套事实。

这些建议应复用已有 ResultReader，不应让 Web/TUI 接管运行时可变对象或重新计算指标公式。

## 5. Trace：四种不同能力必须分开

| 类型 | 输入/事实 | 能回答的问题 | 不能回答的问题 |
| --- | --- | --- | --- |
| Workload trace replay | 到达时间、Session/Turn、长度或原始输入、因果关系 | 真实业务的 burst、会话顺序、缓存复用与负载压力 | 单请求为什么在 GPU 上慢 |
| HTTP lifecycle trace | DNS、连接、请求发送、首 byte、响应读取等客户端时间 | 客户端连接/网络/服务等待的粗分解 | 哪个服务队列或 kernel 消耗了时间 |
| OTel distributed tracing | W3C context、client/server spans、服务请求 ID | 请求跨网关/模型服务的父子关系、服务 queue/prefill/decode 证据 | 未打点的 GPU kernels；未采样请求的细节 |
| GPU/system profiling | DCGM scrape、Nsight Systems/Compute、服务 profiler | 利用率/显存/功耗和 kernel/通信时间 | 用抽样 profile 直接代替正式所有请求吞吐或延迟 |

AIPerf 和 GuideLLM 的 trace replay 是负载输入能力；AIPerf `--show-trace-timing` 是 HTTP 生命周期；EvalScope `AgentTrace` 是模型/工具/环境事件轨迹。三者不能因为名字都有 trace 就被写成“已实现端到端 OTel”。

证据：AIPerf 本地 `README.md:122,157-180,222`；[HTTP Trace Metrics 官方说明](https://github.com/ai-dynamo/aiperf/blob/main/docs/tutorials/http-trace-metrics.md) 本地 L9-L19,L52-L72；GuideLLM `README.md:59,64`；EvalScope 本地 `api/agent/trace.py:16-45,47-80,83-112`，[官方 AgentTrace](https://github.com/modelscope/evalscope/blob/main/evalscope/api/agent/trace.py)。

### 5.1 本项目当前边界

当前正式事实仍经 Metrics → Saver → SQLite → ResultReader。Observer 是独立进程；运行展示读已提交事实，TUI/Hook/IPC 不是结果权威。当前文档明确采样输出事件走临时诊断通道直达 Observer/OTLP，不进入 SQLite；不要沿用旧实现记忆，称所有细粒度 Trace 都能从 SQLite 历史重建。

证据：[architecture.md L346](../architecture.md#L346)、[observation.md L18-L29,L99-L111](../observation.md#L99)。

`request_timeline` 当前明确区分 trace_disabled、clock_not_observed、select_turn，以及 sampled/未获得/已过期的输出细节；客户端区段命名为“等待首输出”“等待协议结束”，TPOT 是关联指标而不是独立执行阶段。已有这些缺失状态，应保留并扩展服务证据，不能用完整-looking 的线段掩盖没有打点。

证据：[projections.py L101-L169](../../perf_benchmark/app/results/projections.py#L101)、[observation.md L133](../observation.md#L133)。

### 5.2 vLLM / SGLang 优先的真实验收

对用户优先部署，最小闭环是：一个真实 OpenAI-compatible 请求 → 客户端 W3C traceparent → 服务继承 → 同一 OTLP 后端 → 验证 Trace ID、parent/child 和服务 request ID → 与同一 Run/Trial/Attempt 关联。这个闭环应先以单请求、完整采样验证，再覆盖并发、重试、失败、取消；不能从“Tempo 能打开”“客户端发了 traceparent”推定服务继承成功。

服务版本与启动参数决定可观测范围；SGLang 的请求级 TPOT、ITL 和 vLLM 服务 Prometheus histogram 是诊断事实，不能替代客户端 MeasurementFact。正式与服务端数据允许边界不同，显示时注明 source、时间范围、采样和单位。

依据：[vLLM Production Metrics](https://docs.vllm.ai/en/latest/usage/metrics/)、[SGLang Production Metrics](https://docs.sglang.ai/references/production_metrics.html)、本项目 [plugin-runtime HTTP timing](../plugin-runtime.md#L144)、[request-analysis evidence ownership](../request-analysis.md#L92)。本次未运行真实服务端 Trace，因此该闭环仍为验收待完成项。

### 5.3 GPU 与 profiling 的部署选择

AIPerf 支持 DCGM、local pynvml 与 AMD amdsmi；其文档明确不同 vendor 的指标不能未经语义校验直接横比。这说明成熟工具将 GPU telemetry 视作独立采集能力。本项目已允许后台关联 DCGM，Nsight 由环境所有者主动采集并导入 summary；保持此边界，不把自动启动 profiling 放进普通正式压测。

证据：AIPerf 本地 `docs/tutorials/gpu-telemetry.md:15-25,40-58`；[官方 GPU telemetry](https://github.com/ai-dynamo/aiperf/blob/main/docs/tutorials/gpu-telemetry.md)；本项目 [observation.md L32](../observation.md#L32)、[request-analysis.md L92-L105](../request-analysis.md#L92)。

## 6. 成熟通用工具提供的补充模式

**k6** 的 HTTP duration 不含初始 DNS/connection，timestamp 在 response body 完成或 timeout 时发出；不能拿它的 `http_req_duration` 直接称为本项目 E2E。值得复用的是 check/threshold、场景分组、dropped work 的事实透明度。证据：[k6 metrics reference](https://grafana.com/docs/k6/latest/using-k6/metrics/reference/)。

**Locust** 的 CSV history 是 current 10s sliding window，定期写入，和全运行 aggregated stats 分开。这个模式支持本项目继续把实时图的时间桶、窗口显示与终态统计分开，而不令用户把运行中 P99 当最终结果。证据：[Locust stats exports](https://docs.locust.io/en/stable/configuration.html#save-test-statistics-in-csv-format)。

**GenAI-Perf** 的可选 plots 能把 TTFT、request latency、ISL/OSL 和位置关联，适合快速发现 workload-sensitive tail。本项目已具备画像分组，后续应由 ResultReader 派生图，先做请求长度/多模态因素对尾延迟的解释，避免复制另一个结果导出协议。证据：[GenAI-Perf visualization](https://docs.nvidia.com/deeplearning/triton-inference-server/user-guide/docs/perf_analyzer/genai-perf/README.html#visualization)。

**MLPerf LoadGen** 是公平、可复用的负载与测量模块；其网络模式同时区分 performance、accuracy、peak performance、compliance 和 power。这类模式适合作为实验约束与证据纪律的参照。本项目实现通用 serving benchmarking，不应在没有 MLPerf workload/rules/official run evidence 的情况下称某个普通 Trial 为 MLPerf 合规结果。证据：[官方 LoadGen](https://github.com/mlcommons/inference/blob/master/loadgen/README.md)、[MLPerf Datacenter](https://mlcommons.org/benchmarks/inference-datacenter/)。

## 7. 分阶段补齐与验收

| 优先级 | 工作 | 所属模块 | 验收标准 | 本次状态 |
| --- | --- | --- | --- | --- |
| P0 | HTML 解释指标语义、usage、不可用状态、样本资格与可比条件 | Exporter | 渲染后存在语义说明；unavailable null 和原因保留；不扫请求详情、不新增网络依赖 | 已实现；主任务集中验证 |
| P0 | vLLM / SGLang 同条件流式/非流式/embedding/rerank统计核对 | Executor/Metrics/Reader 的既有路径 | 计时事件、usage、资格、分母、单位和 unavailable 可追溯；不是只比较一个 P99 | 本次未执行真实服务 |
| P0 | 服务 Trace inheritance 和 request-ID 关联 | Observation/Hook 与服务配置 | 相同 Trace ID、正确 parent/child、具体服务 request ID；覆盖 retry/failure/cancel | 本次未执行真实服务 |
| P1 | 固定重复实验可比条件与置信区间展示 | 应用/Exporter | 每重复 Trial 可追溯；缺少重复/差异条件不判为稳定改善 | 已有底层 repetition statistics；产品验收待完成 |
| P1 | ITL/TPOT 首 chunk 多 token 的公开定义与协议证据研究 | Executor fact + Metrics contract | 不用字符/事件伪造 token；保留缺失；公式变化版本化并纵向更新 | 本次只发现边界，未改公式 |
| P1 | HTTP connect/send/receive 与服务 span 联合定位 | Rust transport/Observation | 原始计时边界明确；开关同条件 A/B，客户端 CPU/RSS/尾延迟无不可接受退化 | 需要另行性能实现与验证 |
| P2 | GPU/单位效率/Pareto 导出 | Exporter/Observation | 有有效设备数/功率/时间范围；数据缺失不输出伪效率 | 有诊断关联基础，不宣称已完成 |

性能验收至少需要交替多组 Observation off/on 的相同服务、模型、数据、tokenizer、stream、并发/速率和采样设置，记录请求吞吐、TTFT/E2E tail、CPU/RSS、event-loop lag、writer backlog 和数据覆盖。启用详细服务 tracing 或 Nsight 的运行应作为诊断实验单独标记，不能污染正式无 Trace 基线。

## 8. TypeSafe 智能判断的适用边界

统计公式、SLO 阈值、计时边界、token 来源、分母、协议解析和失败/取消事实都应继续 deterministic；不适合用智能判断替代。可考虑在**离线解释层**把自由文本实验备注/诊断 summary 归入有限证据类型，或者给出带置信度的瓶颈假说，然后让用户查看原始证据。输出必须是 typed choice/evidence coverage，不能覆盖正式 metric 或自动宣布容量通过。

这个机会不意味着本次安装 TypeSafe SDK、在热路径调用模型或建立新质量事实。可解释的单次离线原型比预建配置框架更适合先完成最小端到端闭环。

## 9. 限制

本文是源码和官方文档研究，加一项静态报告补齐；没有运行竞品压测，没有证明客户端性能优于这些工具，没有验证目标 GPU/服务端 spans，没有证明任何容量阈值。部分 comparator 是缺少 Git 信息的本地快照，在线 main 与本地路径存在差异；比较时必须先锁定实际部署版本。
