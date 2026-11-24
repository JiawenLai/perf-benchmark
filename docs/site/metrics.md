# 指标与结果

按当前测量契约解释计时点、公式、统计窗口和不可用原因。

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

按明确选中的 Run、Trial、窗口与成功样本范围阅读分位数和吞吐。并发上限是配置量，实际到达和在途并发来自运行事实。Goodput 还取决于所配置的 SLO 与达标分母。

`openai-chat` 可设置 `pipeline.metrics.settings.aisbench: true`，额外输出 `aisbench_total` 与 `aisbench_stable`。参考报表使用首末 JSON 数据帧的时钟，分别保留自己的统计范围和分词来源。

详见[完整指标说明与工具对照](../serving-benchmark-metrics.md)，以及[AISBench 报表设置](../user-guide.md#在同一次-chat-压测中查看-aisbench-口径)。
