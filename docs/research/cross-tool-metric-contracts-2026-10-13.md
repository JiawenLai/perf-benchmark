# Mock 跨工具比较的指标契约与独立校验

本文件给出本地六份源码的指标口径、归一化规则与验收方法。实际 CLI 运行记录、配置、服务事件日志和测得数值由同轮跨工具实验报告提供。本文件中的理想数值是可计算的 mock 基线，不冒充实测结果。

Git 保留本契约、[精简结果摘要](evidence/cross-tool-mock-accuracy-2026-10-13.json)和重跑代码；原始日志、SQLite / Parquet、工具原生报告及完整运行目录只保留在本地。本文及同轮报告中的原始证据链接仅在拥有对应本地文件时可访问。

不能仅凭指标名称相同判定结果应该相同。必须同时匹配时间起止点、请求样本集合、token 来源、统计分母、单位和窗口。某工具与多数工具一致，也不构成独立正确性证明。

2026-10-17 复核：下文第 6.1 节对 vLLM Chat「usage-only 更新请求结束时钟」的描述适用于当时的本地快照，不适用于同日读取的 upstream `main`。当前 Chat completions 路径只在 `choices` 非空时推进 `most_recent_timestamp`，usage 与 `[DONE]` 不进入 latency。2026-10-18 再读 `main` `da9134bc`，该结束点未变；把本项目协议 E2E 代入 `(E2EL − TTFT) / (N − 1)` 会偏离这一版 vLLM。维持中的公式和结束点对照在 [服务压测指标对照](../serving-benchmark-metrics.md)，不另建一套窗口或指标名。本文件仍是 2026-10-13 本地快照的审计记录。

## 1. 审计来源

| 工具 | 本地源码根目录 | GitHub 项目 | 版本边界 |
| --- | --- | --- | --- |
| 本工具 | `/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored` | 当前仓库 | 审计开始时 HEAD `b72de0d808280ecea2f0fd0e1e168be267f14f60`；本轮未提交修改另行记录 |
| EvalScope | `/Users/zcw/Desktop/workspace/evalscope` | [modelscope/evalscope](https://github.com/modelscope/evalscope) | 本地 HEAD `0e383e5fd2cf20882d14ac6ad3c8cd4e0a72bd95` |
| vLLM | `/Users/zcw/Desktop/workspace/vllm-main` | [vllm-project/vllm](https://github.com/vllm-project/vllm) | 本地快照无 `.git`，不能声称某 upstream commit |
| GuideLLM | `/Users/zcw/Desktop/workspace/guidellm-main` | [vllm-project/guidellm](https://github.com/vllm-project/guidellm) | 本地快照无 `.git` |
| AIPerf | `/Users/zcw/Desktop/workspace/aiperf-main` | [ai-dynamo/aiperf](https://github.com/ai-dynamo/aiperf) | 本地快照无 `.git` |
| AISBench | `/Users/zcw/Desktop/workspace/benchmark` | [AISBench/benchmark](https://github.com/AISBench/benchmark) | 本地 HEAD `0317fdeec7d0fe186657e9d843cb4a6a860731ca` |

结论适用于这些本地快照。复现时应另外保存关键源文件 SHA256、实际工具版本和完整命令，尤其是没有 Git 元数据的三个目录。

## 2. 使用可计算的服务事实作为 oracle

流式基础负载：40 个请求，每请求 32 个 prompt tokens、8 个 completion tokens；服务从接受请求到首内容输出等待 180 ms，之后每个内容事件相隔 40 ms，每个事件恰好一个共享 tokenizer 的 token。并发分别为 1 和 4。服务对流式与非流式返回相同内容和相同 usage，非流式在最后内容准备好后返回完整 JSON。

定义客户端时间点：`S` 为开始请求，`F` 为首内容输出的接收时间，`L` 为末内容输出的接收时间，`U` 为末 usage JSON 的接收时间，`E` 为协议响应完成时间。本工具 Chat 流式在读取到 `[DONE]` 时完成，不额外等待之后的 HTTP EOF；非流式在完整 JSON 正文读取完成时结束。`K=8`，`P=32`，内容输出事件数 `M=8`。基础情况 `U≈L≈E`，专项分别改变这三个时间点。

在忽略客户端、网络和事件循环开销时：

| 可计算事实 | 理想值 |
| --- | --- |
| `F-S` | 180 ms |
| `L-S` | `180 + 7×40 = 460 ms` |
| `(L-F)/(K-1)` | 40 ms/token |
| 内容事件的相邻间隔 | 7 个 40 ms |
| 包含首 token 的平均输出时间 | `460/8 = 57.5 ms/token` |
| 输入 token 总量 | `40×32 = 1280` |
| 输出 token 总量 | `40×8 = 320` |
| C=1 的理想请求吞吐 | `40/(40×0.460) ≈ 2.173913 req/s` |
| C=4 的理想请求吞吐 | `40/(10×0.460) ≈ 8.695652 req/s` |
| C=1 / C=4 的理想输出吞吐 | `17.391304 / 69.565217 tok/s` |

这些吞吐数值只适用于精确的闭环并发与完全无额外开销的理想批次。实际验收首先根据服务事件日志确认接受请求数、实际并发、每次输出时间与 usage，再用各工具的原始客户端时间独立重算公式。服务侧接受时间不能冒充客户端请求开始时间。

## 3. 逐请求指标映射

| 本工具公开指标 | 公开单位及公式 | 可比较的外部指标 | 比较条件 |
| --- | --- | --- | --- |
| `ttft` | s，`(F-S)/1e9` | vLLM TTFT、EvalScope first-chunk latency、GuideLLM `time_to_first_token_ms`、AIPerf `time_to_first_token` | 外部工具首事件必须确实是首内容输出；统一为 ms 后比较 |
| `time_to_last_output` | ms，`(L-S)/1e6` | AIPerf `request_latency`；GuideLLM last-token 时间可派生同值 | AIPerf 明确排除 usage-only；不能直接把所有工具的 E2E 都映射到此处 |
| `e2e` | s，`(E-S)/1e9` | GuideLLM `request_latency`；JSON 非流式的各工具请求延迟 | 流式情况下先查末尾 JSON / DONE / EOF 的计时边界 |
| `response_drain` | ms，`(E-L)/1e6` | 外部工具通常没有同名指标 | 对相同请求应满足 `e2e×1000 = time_to_last_output + response_drain` |
| `tpot` | ms，`(L-F)/(K-1)/1e6` | GuideLLM `inter_token_latency_ms`；AIPerf 默认 `inter_token_latency` | 首块一个 token；vLLM / EvalScope / AISBench 使用的末时刻可能含末尾非内容 JSON |
| `itl` | ms，池化所有内容输出事件相邻接收间隔 | AIPerf `inter_chunk_latency`；vLLM ITL；EvalScope inter-chunk latency；AISBench ITL | 所有工具选择相同的内容事件，空角色块、结束块、usage 块须单独识别 |
| `input_tokens` / `output_tokens` | tokens，服务 `usage` | 各工具服务 usage 或同一 tokenizer 的长度 | 不混用模板前长度、模板后长度、字符长度和 chunk 数 |

本工具的 `ttft` 和 `e2e` 公开单位是秒，而 `tpot`、`itl`、`time_to_last_output`、`response_drain` 是毫秒，不能统一对所有时间字段乘以 1000。内部公式先产生 ms，`catalog.public_value` 仅在该指标公开单位为 `s` 时转换一次。

本工具公式来源：`perf_benchmark/plugins/metrics/standard/formulas.py:43-115`；公开单位和单位转换：`catalog.py:65-73,126-130`。

### 3.1 各工具流式末时刻与空块处理

| 工具 / 分支 | 首时刻与间隔样本 | 请求延迟末时刻 | 源码证据 |
| --- | --- | --- | --- |
| 本工具标准 Metrics | Executor 标记的内容输出事件；相邻样本按事件序号排序 | 协议响应完成 `E`；同时独立保存 `L` 和 drain | `formulas.py:46-115`；`runtime/http/rusthttp/src/http.rs:294-355` |
| vLLM OpenAI Chat | `choices` 非空便设置 TTFT / ITL；未要求 `delta.content` 非空 | 最后非 DONE JSON，usage-only 也更新时间 | `vllm/benchmarks/lib/endpoint_request_func.py:400-424` |
| vLLM OpenAI Completions | `choices` 非空；text 可以为空 | 最后 choices JSON；usage-only 分支不更新时间 | 同文件 `227-257` |
| EvalScope OpenAI Chat | `choices` 非空便设置 first-chunk latency / inter-chunk latency；未要求内容非空 | 最后非 DONE JSON，usage-only 更新时间 | `evalscope/perf/plugin/api/default_api.py:149-186` |
| GuideLLM OpenAI HTTP | handler 返回正数 iterations 才更新 token iteration；不是所有原始 SSE 行 | 退出 HTTP stream 后 `request_end` | `src/guidellm/backends/openai/http.py:340-383` |
| AIPerf | `content_responses`，排除 usage-only；ICL 是这些内容响应的相邻时间 | 最后 `content_responses[-1]` | `request_latency_metric.py:36-49`，`ttft_metric.py:44-56`，`inter_chunk_latency_metric.py:50-74` |
| AISBench BaseAPI | 每个非空、非 comment、非 DONE 的 SSE JSON 都记录时间，包括 role-only / usage-only | 最后记录的 JSON | `ais_bench/benchmark/models/api_models/base_api.py:282-309`；`summarizers/default_perf.py:167-177` |

所以必须保留三个不同事实：首内容延迟、末内容延迟、协议响应完成延迟。延迟 usage-only 或延迟 DONE 是有意改变这些边界的测试，不是噪声。

### 3.2 TPOT 与 ITL 的重名差异

GuideLLM 的 `time_per_output_token_ms=(last_token-S)/K` **包含首 token**。它的 `inter_token_latency_ms=(L-F)/(K-1)` 才对应本工具的 `tpot`。基础情况分别为 57.5 ms 和 40 ms，不能强求一致。来源：`src/guidellm/schemas/base/request_stats.py:258-297`。

AIPerf 的 `inter_token_latency` 是每请求一个 decode/token 平均值，默认 `(request_latency-TTFT)/(OSL-1)`；`inter_chunk_latency` 才是所有 chunk 间隔的列表。来源：`src/aiperf/metrics/types/inter_token_latency_metric.py:19-102` 与 `inter_chunk_latency_metric.py:10-74`。

本工具 `itl`、vLLM ITL 和 AISBench ITL 是池化事件间隔分布。请求输出长度不等时，长请求贡献更多 interval；每请求 TPOT 的算术平均则每个请求权重相同。两个 P99 不属于同一分布。

## 4. 成功、失败、token 总量与吞吐窗口

| 工具 | 请求 / token 计数与窗口 | 源码证据 |
| --- | --- | --- |
| 本工具 | 请求分布选窗口内开始且最终成功的 Turn；吞吐计成功且在窗口内完成的 Turn；token 总量来自成功请求服务 usage；overall 边界还包含 Session / Attempt 的调度生命周期 | `distribution_calculations.py:55-65,189-254`；`window_calculations.py:45-63,138-150`；`backend.py:241-272` |
| EvalScope | 总请求包含失败；latency / token 累加只成功；窗口为所有非 warmup 请求最早 `start_time` 到最晚 `completed_time`；QPS=成功数/窗口 | `utils/benchmark_util.py:230-255,287-333` |
| vLLM | 成功请求参与 TTFT / TPOT / ITL / token 统计；request throughput=成功数/整个 main benchmark 函数计时段；计时包括任务发放、并发等待和收尾至 gather 完成 | `vllm/benchmarks/serve.py:581-615,730-752,974-1048` |
| GuideLLM | successful / incomplete / errored 分开保存；有 active measurement 起止点与请求起止点；速率分布另按事件与时间权重计算，不能用所有 rate.mean 代替总量/总时间 | `benchmark/schemas/metrics.py:48-54,133-139,285-327`；`schemas/base/statistics.py:315-385` |
| AIPerf | `request_count` 是 valid request count；全运行 duration 由 min request 与 max 内容响应派生；显式分析窗口时吞吐改用 observation duration；一些 latency percentile 明确包含已产生内容的失败请求 | `request_count_metric.py:8-24`；`benchmark_duration_metric.py:11-45`；`metric_dicts.py:217-238`；`ttft_metric.py:24-27` / `request_latency_metric.py:25` |
| AISBench | 总请求、失败、成功分别计数；Default calculator duration 为最大 end_time−最小 start_time；request throughput=success_count/duration；token 总量由成功记录转换后求和 | `calculators/default_perf_metric_calculator.py:64-85`；`base_perf_metric_calculator.py:442-511` |

以上外部路径均相对第 1 节列出的对应源码根目录。

重试关闭时，应严格相等：服务正式请求数、工具 admitted 请求数、成功数、失败数、服务 usage 的输入 / 输出整数总量。启用重试后必须分别核对 Attempt 数与最终 Turn 数，不能只比较最终成功数。

相同服务配置与相同负载并不保证每个工具的吞吐完全相等：客户端发压空隙、调度窗口、连接复用、解析工作和结束计时都可改变分母。报告必须分别保留工具原生窗口、原生吞吐及按可见请求事实重算的共同口径；不能拿归一化数值替换原生结果。

### 4.1 Warmup 与预检查

首轮计量基线使用 warmup=0，记录并排除 readiness / 测试连接请求，并为每个工具运行单独的服务场景或明确重置计数。

- EvalScope 在 metrics consumer 中跳过 `is_warmup`，不写正式 result DB；`--no-test-connection` 控制额外连接测试。来源：`core/metrics_consumer.py:86-101,138-150`。
- vLLM readiness check 与 num_warmups 在 `benchmark_start_time` 之前；warmup 结果不进入主 outputs。来源：`vllm/benchmarks/serve.py:873-898,974`。
- GuideLLM 显式区分 warmup / active / cooldown，关闭 warmup 时 measurement start 设为 first request start。来源：`benchmark/schemas/accumulator.py:80-91,181-192`。
- AISBench warmup 单独返回 warmup_results，不应混入 performances 正式请求。来源：`openicl/icl_inferencer/icl_base_api_inferencer.py:151-219`。
- AIPerf 应在实际 CLI 中显式关闭 warmup 并核对正式 per-request 行数；该项以运行配置和导出的正式记录为验收证据。

## 5. 分布统计算法

本工具使用 `stddev_samp` 与 `quantile_disc`。vLLM 使用 NumPy `std`（默认总体标准差）和 `percentile`（默认线性插值）；AISBench 用 NumPy `percentile`，并把显示数值 round 到 4 位。AIPerf 的 inference metric 聚合也使用 ddof=0 和线性 percentile。来源分别为：

- 本工具 `distribution_calculations.py:77-79`。
- vLLM `vllm/benchmarks/serve.py:735-752`。
- AISBench `base_perf_metric_calculator.py:114-152`。
- AIPerf `src/aiperf/metrics/metric_dicts.py:70-95`。

同一原始样本 `[100, 200] ms`：本工具 P50=100 ms、样本 std≈70.7107 ms；NumPy 线性 P50=150 ms、总体 std=50 ms。这是算法差异，不是计时错误。N=40 时样本 std / 总体 std=`sqrt(40/39)≈1.012739`，但近零 std 的相对差没有解释价值。

验收分两层：首先每个工具按自己的公开算法从原始样本独立复算；然后对共同样本统一算法后作跨工具比较。均值、最小值、最大值可直接比较；std 和 percentile 必须记录算法。不能因为 P99 差异而放宽所有指标阈值，也不能把离散分位数暗中改成插值分位数。

## 6. 专项反例与预期结果

### 6.1 末 token 后延迟 120 ms 再发 usage

保留 `F=180 ms`、`L=460 ms`，`U≈E=580 ms`。本工具 `time_to_last_output=460 ms`、`e2e≈580 ms`、`response_drain≈120 ms`、TPOT=40 ms；AIPerf request latency=460 ms。vLLM Chat / EvalScope query latency / AISBench E2EL 包含最后 usage，因此≈580 ms，相应 TPOT≈`(580−180)/7=57.1429 ms`。

AISBench ITL 此时池化 7 个 40 ms 间隔和 1 个 120 ms usage 间隔，均值=50 ms；本工具与 AIPerf ICL 的内容间隔均值仍为 40 ms。即使 usage 与末 token 几乎同时发送，AISBench 多出的近 0 ms interval 也会使 ITL 均值接近 `280/8=35 ms`。

应将这些结果标为边界差异，并用各自原始记录证明。多数工具得到 57.1429 ms 不能证明本工具 40 ms 错误。

### 6.2 末 usage 后延迟 120 ms 再发 DONE / EOF

vLLM 与 EvalScope 不把 DONE 当 JSON 计时样本；AISBench 遇 DONE 直接 break。它们的原生 E2E 不包含这段等待。本工具协议响应完成时钟包含等候 DONE 的时间，可以与末内容时钟分开验证；GuideLLM HTTP 也在退出 stream 后才记录 request_end。本工具在 DONE 之后不额外等待 HTTP EOF（Chat decoder 仅在 DONE 返回 done，`plugins/executor/openai_chat/rust/src/decoder.rs:88-144`）。必须检查服务实际发送 DONE / 关闭响应方式与客户端结束契约，而不能统称“最后 chunk”。

### 6.3 role-only、finish-only、usage-only

在首内容前发送 role-only，在末内容后发送 finish-only 与 usage-only。这份 2026-10-13 快照里，vLLM Chat / EvalScope 的 `choices` 判定会将 role / finish 块计入 TTFT / ITL；AISBench 将所有这些 JSON 计入 time_points。该 vLLM 行为仍是 PyPI `vllm==0.32.0` 与未更新的 `rust/src/bench`（止于 2026-10-06）。vLLM main 自 #62341（`dcf8158cdc`）起与本仓库 Chat 一样，content-free 帧不是 streamed output。内容事件口径应仍为 8 个输出事件、7 个内容间隔。该场景验证的是协议事件筛选，不应按原生 TTFT 名称强行逐值对齐。

### 6.4 首块包含多个 token

如果第一内容块包含 2 个 token，总输出8个 token，之后6个 token用240 ms到达，那么真实可观测的后续平均时间为 `240/(8−2)=40 ms`。本工具、GuideLLM，以及 vLLM / EvalScope / AISBench 的传统 `K−1` TPOT 为 `240/7≈34.2857 ms`。

AIPerf 在 `--per-chunk-usage` 获得首内容块真实 token 数时采用 `OSL−first_content_chunk_tokens` 分母；没有该事实时也默认减 1。来源：`inter_token_latency_metric.py:67-102`。

本工具目前没有首内容块的真实 token count，因此传统 TPOT 不能解释为真实逐 token 的 decode latency；准确性报告必须陈述此边界。事件间隔 `itl` 也不能解释为 token 间隔。是否引入首块 usage 是新的测量事实和协议契约变更，不能为了与外部某个数一致直接替换现有公式。

### 6.5 非流式和缺 usage

非流式可核对成功数、token 总量、正文完成 E2E、吞吐；本工具 TTFT / TPOT / ITL 应明确 unavailable / non_streaming_response。EvalScope 非流式 first_chunk_latency=full latency，传统 time_per_output_token 计算可能为 0；外部工具的 0 不能作为本工具应输出 0 的依据。

去除 usage 时，本工具正式 token 指标应 unavailable / usage_not_reported。其他工具可能按本地 tokenizer 估计，GuideLLM 还可按 token iteration 数估计 output_tokens（`request_stats.py:180-189`）。必须标明估计来源，不能使正式服务 token 真值与这些估计量强行相等。

## 7. 预设验收阈值与可重复性

这些阈值用于稳定的本机低并发 mock 基线，必须在看到结果前固定；不是容量性能验收的放宽条件。

| 项目 | 验收条件 |
| --- | --- |
| 正式请求数、成功 / 失败 / 重试数、usage token 总量 | 严格整数相等；没有百分比容忍 |
| 从同工具原始事实独立重算的时间与聚合 | 仅允许输出量化精度的舍入差；建议完整数值误差≤1e-6 ms，原生导出只有4位时按该精度 |
| 跨工具、同边界的 latency 均值 / 中位数 | 差值≤`max(10 ms, 参考值×5%)` |
| 跨工具、同样本算法的 P95 / P99 | 差值≤`max(20 ms, 参考值×10%)`；同时查看每请求异常，不能只看汇总通过 |
| 共同窗口的请求 / token 吞吐 | 相对差≤5%；低吞吐请求数值可附绝对差0.1 req/s，但不能掩盖错误计数或分母 |
| 不同事件筛选、时间末点、统计算法 | 归一化后再比较；原生值标出差异，不作“相差不大”通过判断 |
| 不支持、不可观测、估算量 | 明确标注，不能补零或从 chunk 数伪造 token 真值 |

每个基础 case 至少重复3次；保留每次结果，而不是只选最佳值。工具应串行执行，避免六个客户端竞争同一 mock event loop；配置与命令保持一致的数量、并发、输出限制、重试和 warmup。服务日志应确认真正的 streaming 参数、请求路径、usage、发送分组与连接关闭。

服务事件 oracle 与客户端测量各有边界：服务器 sleep 参数不能替代实际输出时间；服务写出时间不能替代客户端收到时间；客户端原始事实的一致性不能单独证明网络或协议事件筛选正确。因此验收需要三份相互独立的证据：服务事件记录、客户端逐请求事实、正式汇总的独立复算。

## 8. 可供独立复算的输出

| 工具 | 建议读取的实际输出 | 注意事项 |
| --- | --- | --- |
| 本工具 | 正式 SQLite 中最终 Turn、Attempt、usage、测量时刻和 metric points，通过 ResultReader 读取公开结果 | 不拿 exporter 展示值重建真值；核对公开单位与 overall window |
| EvalScope | `benchmark_data.db` 的 `result` 表 | 含 success、start/completed、query latency、first chunk、usage、inter-token-latencies JSON；来源 `utils/db_util.py:56-114,131-138` |
| vLLM | `--save-result --save-detailed` 的结果 JSON | 包含 input/output lengths、TTFT、ITL、start_times、errors；`serve.py:1193-1210`；原生 per-request E2EL 不一定单独导出，不能把 `ttft+sum(itl)` 冒充含 usage 的 Chat latency |
| GuideLLM | 完整 benchmark JSON，包括 successful / incomplete / errored 请求统计与 scheduler measurement bounds | 与汇总 rate 分布分开读取；raw request timing 可复算 per-request latency / token averages |
| AIPerf | profile export 的 per-request JSONL 以及 aggregate JSON | 基线用 `inter_chunk_latency` 对齐本工具 ITL；failed latency percentile 与 successful-only 分布分开处理 |
| AISBench | `performances/<model>/<dataset>_details.jsonl` 和关联保存 time_points 的 DB 引用，以及最终 summary CSV | summarizer 在 `default_perf.py:125-177,231-243` 解析 DB 引用；不能只读格式化表格 |

没有可见原始事实的指标可作工具间观察比较，但应注明无法独立复算。报告必须精确区分：运行成功、跨工具值接近、独立公式正确、协议事件筛选正确、以及真实模型服务性能。这些是不同的证据等级。

## 9. 本轮独立复算发现的实际问题

### 9.1 `window_duration` 公开数值比实际秒数小 1000 倍

这是本工具的真实缺陷，不是工具间口径差异。修复前的本地完整 Pipeline 回归场景中，正式 window 的 `duration_s=0.023646126`，而同一窗口的 `window_duration` metric point 显示单位为 `s`、值为 `0.000023646126`。原始起止纳秒独立计算支持前者。

原因：`window_calculations` 把已经为秒的 `duration` 传入 metric point；`catalog.public_value` 遵守内部时间为毫秒的既有契约，再将公开单位为秒的数值除以 1000。其余 request time metrics 从纳秒先得到毫秒，因此没有同样的问题。

修复在产生该 scalar 时使用 `duration * 1000.0`，使公开转换恰好一次。本次没有更改 window 起止时刻、实际 duration、请求事实、吞吐公式、公开单位或统计定义。`workload_rps` 与 token throughput 原来使用正确秒数作分母，未受此问题影响。

回归证据：`tests/metrics/test_standard.py` 在五窗口场景中根据每个 available window 的原始起止纳秒核对公开 `window_duration`，并将 request throughput×公开 duration 与该窗口内完成请求数核对。`tests/performance/test_cross_tool_ours.py` 另在流式 / 非流式、有成功和 HTTP 500 的真实 Pipeline 中通过 SQLiteResultReader 独立复算同一不变量。三个相关测试已通过；全套检查由本轮执行记录提供。

实验报告应保留修复前运行作为缺陷证据，使用修复后的新运行作最终验收。不能在读取旧结果时乘 1000 后声称原工具正确。runner 的 command metadata 记录实际计算源文件 SHA256，区分同一未提交 HEAD 上的修复前后源码。

### 9.2 归一化导出必须选择具体统计点的 availability

一个完整 MetricRecord 含 `n`、`eligible_n`、`am`、percentile 等多个统计点。非流式时 TTFT 的样本数可以被明确观测为 0，但平均值 `am` 是 unavailable / non_streaming_response。整个指标族的 availability 不能代替选中平均值的 availability。

跨工具 adapter 现在根据 `statistic_metadata["am"]` 或 scalar 的 `statistic_metadata["value"]` 导出选中值的 availability、reason 和 unit；原生记录完整保留。逐请求 ScalarMetricRecord 使用其自身 availability。这是两个当前公开结果契约的正确读取，不改变生产 Metrics 的记录。

两项 stream / nonstream 正式 Reader 行为测试还核对：3个请求中2成功、1失败，严格输入64 / 输出16 tokens，输出角色空块不增加内容事件数；TTFT / TPOT / E2E 从原始纳秒独立复算，汇总采用成功请求 cohort，非流式不可用值保留 None，不能补零。

### 9.3 独立校验脚本与保留的缺陷证据

复现入口为 [verify_ours.py](../../benchmarks/cross_tool_runners/verify_ours.py)：

```bash
uv run python benchmarks/cross_tool_runners/verify_ours.py \
  benchmarks/reports/cross-tool-mock-2026-10-13/ours-s1-r3 \
  benchmarks/reports/cross-tool-mock-2026-10-13/ours-s4-r3
```

它仅从 `raw-resultreader.json` 和 `per-request.json` 读取原始整数纳秒事实，使用 Python 标准库独立复算逐请求值、成功 cohort 的均值、样本标准差、全部7个离散分位数、usage 整数总量，以及 window duration / 请求和 token throughput。latency 计算校验容差固定为 `1e-9 ms`，与跨工具不同运行之间的 `10 ms / 5%` 容差是两层不同的检查。ITL 仅校验首末时间差的望远镜和及实际 interval 样本数，明确不独立验证它的 std / quantiles。

每次输出 `fact-validation.json`，任一检查失败则退出码为1；不会改写原生结果或 `normalized.json`。修复前的 `ours-s1-r2` / `ours-s4-r2` 只有 `window_duration` 检查失败，确认该历史结果确实错误。修复后的 `ours-s1-r3` / `ours-s4-r3` 所有检查通过。正式 Reader 行为测试还向临时导出注入相同的1000倍错误，验证该脚本能够拒绝错误并保持 normalized 原文件不变。
