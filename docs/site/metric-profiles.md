# AgentX 回放指标公式

`agentx-replay` 产生额外的 AgentX 正式测量时段（`agentx_profiling`），公式版本为 `agentx-v1.0.7-derived-v2`。请求按调度记录的 profiling 归属取样，含这些请求在收尾阶段完成的部分。记 `O` 为服务端报告的输出 Token 数，`T₀` 为 profiling 开始，`Dₚ` 为配置的 profiling 时长，`Aₚ` 为实际从 profiling 开始到结束的秒数。

`agentx_request_itl` 的均值以毫秒（`ms`）记录，样本数 `n` 和 `eligible_n` 以 `samples` 记录。读取 `agentx-v1.0.7-derived-v1` 的历史结果时，这两项的数值也表示请求数，旧记录将单位标为了 `ms`。

| 指标名称与代码 | 单位 | 计算公式 | 说明 |
| --- | --- | --- | --- |
| 每请求输出 Token 平均间隔 `agentx_request_itl` | `ms` | 分布 · 对每个有效请求取 `(末输出 − 首输出的毫秒数) / (O − 1)`，再算 `am = Σ 值 / n` | 要求成功流式文本、可观察 TTFT、有效首尾时钟和服务端 `O > 1`。`n` 是该值有效的请求数，`eligible_n` 为 profiling 成功数。两项统计都是计数。 |
| 输出 Token 吞吐 `agentx_output_token_throughput` | `tok/s` | 数值 · `profiling 成功请求的 Σ completion_tokens / Aₚ` | 要求至少一个成功请求且输出用量全量可用。 |
| 首输出时间覆盖率 `agentx_ttft_duration_coverage` | `ratio` | 数值 · `clamp((最晚有效首输出 − T₀) / Dₚ, 0, 1)` | 对有有效 TTFT 的成功请求找末次首输出。没有该信号时为 0。 |
| 可测输出间隔的请求时间覆盖率 `agentx_itl_duration_coverage` | `ratio` | 数值 · `clamp((最晚有效响应完成 − T₀) / Dₚ, 0, 1)` | 对有有效 AgentX 请求 ITL 的请求找末次响应完成。没有该信号时为 0。 |

两种时间覆盖比例均达到 0.95 才通过覆盖检查。运行报告另行记录收尾状态、缓存隔离和场景规则证据。[AgentX Profiling 公式实现](../../perf_benchmark/plugins/metrics/standard/agentx.py)
