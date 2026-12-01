# AISBench 与 AgentX 指标公式

阅读轮次结果时，用统计时段和公式版本确认口径。同一个指标名称可以出现在不同口径中，公式和样本规则按所在窗口读取。

## AISBench 参考报表

`openai-chat` 启用 `pipeline.metrics.settings.aisbench` 时，收尾发布 `aisbench_total` 和 `aisbench_stable` 两个窗口。公式版本为 `aisbench-5205238-v1`。报告取 profiling 阶段的最终请求。成功请求的计时数组使用捕获到的 JSON 数据帧，首末时钟分别记为 `J₁` 和 `Jₖ`，请求发出记为 `S`。已捕获服务端用量时，参考报表优先采用其中有效的正值。某一项缺失或为 0 时，可使用留存的重新分词结果。指标的 `source` 字段记录用量来源。

| 时段名称与代码 | 窗口边界 | 说明 |
| --- | --- | --- |
| AISBench 全时段 `aisbench_total` | `[最早成功请求的 S，最晚成功请求的 Jₖ]` | 成功详情用于延迟和 Token 汇总，请求计数使用全部 profiling 状态。 |
| AISBench 稳定时段 `aisbench_stable` | `[第二次达到目标并发的启动事件，最后一次处于目标并发的事件]` | 用成功请求的开始和结束事件重建并发。按发送时刻闭区间选择成功详情。总数与成功数沿用参考实现的行为，用成功详情中的位置取原状态序列。发生过失败时，详情和计数的样本来源需要分别看。 |

记 `A` 为报告的窗口时长（秒）。本节的 `I` 与 `O` 是该报表读到的输入和输出 Token 数。下表中时钟差用秒计算，延迟指标输出换算为毫秒。没有成功请求时报告不可用，缺少计时或用量时相关值留空。

| 指标名称与代码 | 单位 | 计算公式 | 说明 |
| --- | --- | --- | --- |
| 请求总耗时（E2EL） `E2EL` | `ms` | 分布 · `(Jₖ − S) × 1,000` | 结束于最后一个 JSON 数据帧。 |
| 首数据帧耗时（TTFT） `TTFT` | `ms` | 分布 · 流式 `(J₁ − S) × 1,000`，非流式 `0` | 以首个 JSON 数据帧计时。全体 TTFT 为 0 时该项不可用。 |
| 每个后续输出 Token 耗时（TPOT） `TPOT` | `ms` | 分布 · `(E2EL − TTFT) / (O − 1)` | 非流式、无解码时长或已知 `O ≤ 1` 时参考口径记 0。全体 TPOT 为 0 时该项不可用。 |
| 相邻数据帧间隔（ITL） `ITL` | `ms` | 分布 · 每个相邻数据帧 `(Jᵢ − Jᵢ₋₁) × 1,000` | 按帧汇总间隔。首个具有间隔序列的详情需要存在非零间隔。 |
| 每请求输入 Token 数 `InputTokens` | `tokens` | 分布 · 每请求 `I` | 使用参考报表的用量口径。 |
| 每请求输出 Token 数 `OutputTokens` | `tokens` | 分布 · 每请求 `O` | 使用参考报表的用量口径。 |
| 每请求输出 Token 吞吐 `OutputTokenThroughput` | `tok/s` | 分布 · 每请求 `O / (Jₖ − S)` | 逐请求输出速率。 |
| 每请求预填充 Token 吞吐 `PrefillTokenThroughput` | `tok/s` | 分布 · 流式存在正 TTFT 时 `I / (J₁ − S)`，TTFT 为 0 时取 `0` | 需要报表的 TTFT 项可用。 |
| 测试时长 `Benchmark Duration` | `ms` | 数值 · `(窗口结束 − 窗口开始) × 1,000` | 结束和开始采用上表窗口边界。 |
| 请求总数 `Total Requests` | `requests` | 数值 · `参考报表窗口中的请求数` | Total 统计全部 profiling 状态，Stable 使用上表位置选样。 |
| 失败请求数 `Failed Requests` | `requests` | 数值 · `Total Requests − Success Requests` | 参考报表用成功标记区分。 |
| 成功请求数 `Success Requests` | `requests` | 数值 · `参考报表窗口中标为成功的请求数` | 窗口计数使用该口径的状态选样。 |
| 平均在途请求数 `Concurrency` | `requests` | 数值 · `所选成功详情的 Σ E2EL 秒数 / A` | Stable 的结果限制在配置的最大并发内。 |
| 配置的最大并发数 `Max Concurrency` | `requests` | 数值 · `load_profile.max_concurrency` | 取配置值。未设置时不可用。 |
| 请求吞吐 `Request Throughput` | `req/s` | 数值 · `Success Requests / A` | 除以参考报告时长。 |
| 输入 Token 总数 `Total Input Tokens` | `tokens` | 数值 · `所选成功详情的 Σ I` | 要求所选详情均有输入用量。 |
| 生成 Token 总数 `Total Generated Tokens` | `tokens` | 数值 · `所选成功详情的 Σ O` | 要求所选详情均有输出用量。 |
| 输入 Token 吞吐 `Input Token Throughput` | `tok/s` | 数值 · `Total Input Tokens / A` | 整窗输入速率。 |
| 输出 Token 吞吐 `Output Token Throughput` | `tok/s` | 数值 · `Total Generated Tokens / A` | 整窗输出速率。 |
| 总 Token 吞吐 `Total Token Throughput` | `tok/s` | 数值 · `(Total Input Tokens + Total Generated Tokens) / A` | 两类用量都需要可用。 |

单位为率的指标需要正的可用时长。参考实现计算中出现无穷大或 NaN 时，正式记录保留对应的不可用原因。

### AISBench 统计项

记 `k` 为用于本项计算的样本数，`y[0]…y[k−1]` 为排序值。分位数的排序位置从 0 开始。给定比例 `q`，令 `h = (k − 1) × q`，`i = floor(h)`，`f = h − i`。NumPy 线性分位数取 `(1 − f) × y[i] + f × y[ceil(h)]`。该参考报表的请求统计先保留 4 位小数。对用秒计算的延迟先按此规则处理，再换算为毫秒并保留 4 位小数。

| 统计项名称与代码 | 计算公式 | 说明 |
| --- | --- | --- |
| 数值 `value` | `按上表的窗口公式计算` | 窗口级指标。 |
| 算术平均值 `Average` | `Σ 样本值 / k` | 算术平均值。 |
| 最小值 `Min` | `y[0]` | 最小值。 |
| 最大值 `Max` | `y[k−1]` | 最大值。 |
| 中位数 `Median` | `线性分位数(q = 0.50)` | 偶数样本时对中间两个值插值。 |
| P75 分位值 `P75` | `线性分位数(q = 0.75)` | 75% 分位。 |
| P90 分位值 `P90` | `线性分位数(q = 0.90)` | 90% 分位。 |
| P99 分位值 `P99` | `线性分位数(q = 0.99)` | 99% 分位。 |
| 参考报表样本数 `N` | `Success Requests`，ITL 和 TPOT 取具有非零帧间隔的请求数 | 使用参考报表展示的计数。ITL 的分布样本仍按帧间隔汇总。 |

[AISBench 参考口径实现](../../perf_benchmark/plugins/metrics/standard/aisbench/calculator.py) · [开启报表的配置说明](../user-guide.md#在同一次-chat-压测中查看-aisbench-口径)

## AgentX Profiling

`agentx-replay` 产生额外的 AgentX 正式测量时段（`agentx_profiling`），公式版本为 `agentx-v1.0.7-derived-v1`。请求按调度记录的 profiling 归属取样，含这些请求在收尾阶段完成的部分。记 `O` 为服务端报告的输出 Token 数，`T₀` 为 profiling 开始，`Dₚ` 为配置的 profiling 时长，`Aₚ` 为实际从 profiling 开始到结束的秒数。

| 指标名称与代码 | 单位 | 计算公式 | 说明 |
| --- | --- | --- | --- |
| 每请求输出 Token 平均间隔 `agentx_request_itl` | `ms` | 分布 · 对每个有效请求取 `(末输出 − 首输出的毫秒数) / (O − 1)`，再算 `am = Σ 值 / n` | 要求成功流式文本、可观察 TTFT、有效首尾时钟和服务端 `O > 1`。`n` 是该值有效的请求数，`eligible_n` 为 profiling 成功数。两项统计都是计数。 |
| 输出 Token 吞吐 `agentx_output_token_throughput` | `tok/s` | 数值 · `profiling 成功请求的 Σ completion_tokens / Aₚ` | 要求至少一个成功请求且输出用量全量可用。 |
| 首输出时间覆盖率 `agentx_ttft_duration_coverage` | `ratio` | 数值 · `clamp((最晚有效首输出 − T₀) / Dₚ, 0, 1)` | 对有有效 TTFT 的成功请求找末次首输出。没有该信号时为 0。 |
| 可测输出间隔的请求时间覆盖率 `agentx_itl_duration_coverage` | `ratio` | 数值 · `clamp((最晚有效响应完成 − T₀) / Dₚ, 0, 1)` | 对有有效 AgentX 请求 ITL 的请求找末次响应完成。没有该信号时为 0。 |

两种时间覆盖比例均达到 0.95 才通过覆盖检查。运行报告另行记录收尾状态、缓存隔离和场景规则证据。[AgentX Profiling 公式实现](../../perf_benchmark/plugins/metrics/standard/agentx.py)
