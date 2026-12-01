# 指标与结果

读一条轮次结果时，先看指标和统计项。例如 `ttft` 表示首个输出耗时，`p90` 表示其第 90 百分位。统计窗口决定哪些请求进入这次计算。

- [指标计算公式](metric-formulas.md)列出标准指标和 Serving Goodput 的公式、单位及可用条件。
- [统计值计算公式](statistic-formulas.md)解释均值、分位数、样本数、截尾、加权和跨轮重复统计。
- [AISBench 与 AgentX 指标公式](metric-profiles.md)给出可选报表的单独口径。

## 测量契约与结果格式

当前契约为 `{{measurement-contract}}`，SQLite schema 为 `{{schema-version}}`。Metrics 从请求事实计算指标，Saver 提交 SQLite 并在收尾时校验封存 Parquet。页面和报告通过 ResultReader 读取正式结果。

## 延迟公式

设 S 为发出请求，F 为首个可观察输出事件，L 为最后一个输出事件，E 为协议完成。接收打点位于客户端读取原始 bytes 后、解析 SSE 或 JSON 前。

| 指标 | 公式 | 单位 |
| --- | --- | --- |
| TTFT | F − S | 秒 |
| ITL | 相邻输出事件的接收时间差 | 毫秒 |
| TPOT | (L − F) / (completion_tokens − 1) | 毫秒 |
| E2E | E − S | 秒 |
| 响应收尾 | E − L，仅流式 | 毫秒 |

例如 F、L、E 分别出现在发送后的 300、720、750 ms，服务返回 5 个 completion tokens。TTFT 为 0.300 秒，TPOT 为 105 ms，E2E 为 0.750 秒。最后 30 ms 是响应收尾。

## Token 与不可用

可观察输出由 SSE 帧的 content、reasoning、tool、refusal 组件决定。role、usage 和结束标记不产生输出事件。同次读取的多帧可共用时间戳，ITL 的零间隔保留。

标准指标使用服务端 usage。本地 tokenizer 用于离线画像等用途。非流式 TTFT、ITL、TPOT 标为不可用。TPOT 还要求文本输出、服务端 completion tokens 大于 1、可观察到首尾时间且时间递增。允许完成的空 Completions 流可进入成功样本，输出事件仍为空。

## 统计窗口与对照

标准窗口从 `B` 开始，包含 `B` 当时的事件，在 `C` 之前截止。时钟以纳秒计，速率公式里的 `D` 是 `(C − B) / 10⁹` 秒。整个测试时段由已保存的 Turn、Session 和 Attempt 时钟确定，取最早的起始时间到最晚的结束边界加 1 ns。

| 时段代码 | 名称 | 窗口计算与可用条件 |
| --- | --- | --- |
| `overall` | 整个测试时段 | 使用已观测的完整范围 `[B, C)`。 |
| `hold` | 目标负载保持时段 | 从 `调度起点 + 爬坡时长` 到 `调度起点 + 爬坡时长 + 保持时长`。要求负载计划完整执行。 |
| `last30s` | 最后 30 秒 | 从 `max(B, C − 30 秒)` 到 `C`。 |
| `drop_first_20pct` | 去除开始 20% 时长 | 从 `B + floor(0.2 × (C − B))` 到 `C`。 |
| `steady_occupancy` | 并发稳定时段 | 取实际在途请求数连续达到 `ceil(目标并发 × steady.min_ratio)` 的最长区间。默认比例为 0.95，区间最短 1 秒，可用 `steady.min_duration_s` 配置。 |
| `steady_strip_10pct` | 稳定时段（去除首尾各 10%） | 在并发稳定时段的两端各裁去 `floor(稳定区间长度 × 0.1)` 纳秒。需要可用的稳定区间。 |

逐请求延迟和终态计数通常按发送时刻选样，需求速率按调度事件选样，吞吐通常按完成时刻选样。每个指标的计算表标明具体选样时钟。工作台图表以毫秒显示延迟，以百分比显示比例。正式结果使用各指标各自的单位，例如 TTFT 与 E2E 为 `s`、TPOT 与 ITL 为 `ms`、达标比例为 `ratio`。

`openai-chat` 可设置 `pipeline.metrics.settings.aisbench: true`，额外输出 `aisbench_total` 与 `aisbench_stable`。参考报表使用首末 JSON 数据帧的时钟，分别保留自己的统计范围和分词来源。

详见[窗口实现](../../perf_benchmark/plugins/metrics/standard/windows.py)、[完整指标说明与工具对照](../serving-benchmark-metrics.md)和[AISBench 报表设置](../user-guide.md#在同一次-chat-压测中查看-aisbench-口径)。
