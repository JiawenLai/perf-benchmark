# 开源压测工具的结果存储策略

核对日期：2026-09-29。只读研究；没有修改产品代码。官方在线文档与固定提交源码是下述结论的依据；本地目录用于交叉核对，不把下载目录自动视为上游最新版本。

## 结论

成熟工具主要采用三种取舍：固定列逐请求记录、周期聚合、可选详细导出。文件小不一定代表对等事实保存得更高效，也可能没有保存逐请求事实。**我方可以借鉴固定结构、指标定义与值分离、批量写入和压缩；不能把舍入直方图、采样或聚合报告伪装成全量精确 Attempt/Turn 事实。**

| 工具 | 常用/默认结果粒度 | 明细与原文 | 长时间增长和可借鉴点 |
|---|---|---|---|
| JMeter | 配置结果输出（例如 `-l test.jtl`）后默认 CSV，每个 sample 一行；列名写在表头 | 默认不保存 response data、sampler data、request/response headers；XML/相关配置可增加内容 | 全量 sample 文件仍按请求数增长。借鉴固定列、只存事实值和按需字段；CSV 的毫秒精度不能直接替代我方纳秒事实 |
| Locust | 请求名称/方法聚合统计；`--csv` 提供统计、失败、异常和周期历史 | `--csv-full-history` 是所有 endpoint 的聚合历史，不是逐请求历史；逐请求审计需另行实现 request event 消费 | 稳定 endpoint 基数下主要按时间窗增长；不能提供我方全量请求下钻。响应时间直方图会舍入，分位数精度不等价 |
| k6 | 默认结束时输出汇总；通过 `--out` 选择持续输出 | JSON/CSV 输出逐指标点；JSON 有独立 Metric 定义和 Point 值，支持 `.gz` | 一次请求产生多个 metric points；打开全量输出仍随请求/指标点增长。借鉴定义和值分离及流式压缩 |
| AIPerf | 汇总 JSON/CSV，并支持 `profile_export.jsonl` 逐请求指标记录 | raw 导出可带完整响应；server metrics 的 raw JSONL/Parquet 为显式选择 | JSONL 不是天然紧凑；官方说明 server raw 长测可能产生很大文件。可借鉴详细级别的明确边界 |
| GuideLLM | JSON/YAML 序列化报告，包含汇总和请求条目 | reservoir sampling 可限制报告中的请求样本及完整输入/输出保留；运行时轻量请求 stats 仍保存 | 必须区分报告样本量与运行时全量 stats；不能据 sampling 推断内存或全部处理成本恒定 |
| EvalScope | SQLite `result` 表逐请求，标量字段类型化，额外汇总 JSON | 当前源码还保存 request、编码的 response_messages、JSON inter-chunk latency | 可借鉴固定数值列；含原文和逐事件数组并非极小存储方案，仍线性增长 |
| vLLM bench serve | 默认不保存结果；`--save-result` 保存 JSON 汇总 | `--save-detailed` 才包含逐请求响应、错误、TTFT/TPOT 等 | 小汇总文件不能与我方默认全事实库比较；完整详细输出也随请求数增长 |

## JMeter：紧凑的 sample 行，而非整对象快照

官方 listeners 文档列出 CSV 默认项、表头和数据列。`elapsed` 与 `timeStamp` 使用毫秒。response data 不支持 CSV；request/response headers、samplerData 默认关闭。`autoflush=false` 避免逐行 flush 成本，官方同时说明开启会改善崩溃时的数据丢失风险但降低性能。因此其持久化耐久性不能直接等同我方每批 SQLite 事务及 flush 确认。官方推荐 CLI、少 listener、CSV 和只保存需要的数据。

来源：[Listeners 与默认配置](https://jmeter.apache.org/usermanual/listeners.html)、[Best Practices](https://jmeter.apache.org/usermanual/best-practices.html)、[固定提交 jmeter.properties](https://github.com/apache/jmeter/blob/ae8f85eee0b6e0f627ca7d241863496de681a044/bin/jmeter.properties)。

## Locust：以统计压缩数据量，需要承认信息损失

`--csv` 的 stats/failures 为 endpoint 聚合，history 默认只写 Aggregate；full-history 增加每个 stats entry 的周期行。官方文档中的写入间隔文字与最新源码可能不同，因此不要把某个秒数当作持久契约；核对的源码 `CSV_STATS_INTERVAL_SEC=1`。

当前源码 `bucket_response_time` 对 <100ms 舍入整数，对 <1000ms 舍入到十，对 <10000ms 舍入到百，其余舍入到千；分位数来自这些桶。均值和计数的保存策略与分位数不同，不能笼统说“所有统计都近似”。这能减少分布状态，但不保留每个请求原始时序、身份或精确分位数。

来源：[稳定版配置文档](https://docs.locust.io/en/stable/configuration.html)、[固定提交 stats.py](https://github.com/locustio/locust/blob/6a775b027c815339abe58973d9cd7781d6a96d52/locust/stats.py#L124)。

## k6：指标定义与数值点分离

默认 summary 与实时 point output 是不同产品选择。JSON 输出使用 `type=Metric` 保存指标类型/阈值等定义，`type=Point` 保存时间、值和 tags，并通过 metric 名称关联。文件后缀 `.gz` 启用 gzip。这个设计可借鉴为 SQLite 中的指标字典加紧凑值，但 tags 等仍会重复；它不是全量请求最小空间证明，也没有我方 Session/Turn/Attempt 语义。

来源：[Results output](https://grafana.com/docs/k6/latest/get-started/results-output/)、[JSON output](https://grafana.com/docs/k6/latest/results-output/real-time/json/)。

## LLM 工具的具体边界

- **AIPerf**：官方列出逐请求 `profile_export.jsonl` 和汇总文件；server metrics 默认汇总 JSON/CSV，raw JSONL/Parquet 属于另选格式。不能把 server metrics Parquet 推广成“所有请求默认以 Parquet 保存”。[Profile exports](https://docs.nvidia.com/aiperf/tutorials/metrics-analysis/working-with-profile-export-files)、[CLI server-metrics-formats](https://docs.nvidia.com/aiperf/reference/command-line-options)、[JSON schema](https://docs.nvidia.com/aiperf/dev/server-metrics/ai-perf-server-metrics-json-export-schema)。本地 `aiperf-main` 无 `.git`，核对了 `docs/tutorials/working-with-profile-exports.md`，未断言目录对应某个提交。
- **GuideLLM**：核对上游 `99a50a3e73c283ca2908aef395aae9c9ae6cae79`。`requests_stats` 为列表；`sample_size` 控制完整数据保留和 `get_sampled()` 输出的条目，`GenerativeBenchmark.from_accumulator` 使用该方法。不能将“抽样导出”解释成“所有请求不再产生轻量统计”。[accumulator.py](https://github.com/vllm-project/guidellm/blob/99a50a3e73c283ca2908aef395aae9c9ae6cae79/src/guidellm/benchmark/schemas/accumulator.py)、[benchmark.py](https://github.com/vllm-project/guidellm/blob/99a50a3e73c283ca2908aef395aae9c9ae6cae79/src/guidellm/benchmark/schemas/benchmark.py)、[serialized.py](https://github.com/vllm-project/guidellm/blob/99a50a3e73c283ca2908aef395aae9c9ae6cae79/src/guidellm/benchmark/outputs/serialized.py)。本地无 `.git`；后两文件与该提交一致，accumulator 文件不完全一致，结论以上游为准。
- **EvalScope**：本地提交 `0e383e5fd2cf20882d14ac6ad3c8cd4e0a72bd95`，另核对上游 `6f1400f1bf0eea7ea31351597dc0bae0c1d8afe0`。`create_result_table` 使用 REAL/INTEGER 标量，`insert_benchmark_data` 把 inter-chunk latency 编成 JSON，将 response_messages pickle+base64。这不是我方应引入的可信反序列化路径；值得借鉴的是类型化数值。[db_util.py](https://github.com/modelscope/evalscope/blob/6f1400f1bf0eea7ea31351597dc0bae0c1d8afe0/evalscope/perf/utils/db_util.py)。
- **vLLM**：官方 `--save-result` 和 `--save-detailed` 默认均 false；本地 `vllm/benchmarks/serve.py` 在 `not args.save_detailed` 时删除详细字段，最后写 JSON；本地无 `.git`，不赋予提交号。[官方参数文档](https://docs.vllm.ai/en/latest/cli/bench/serve.html)。

## 对本项目重构的推论

以下为设计推论，不是上游性能测试结果。

1. **先消除重复表达**：独立的指标定义字典、typed 数值、公共 request profile/metadata 字典；Turn 与最终 Attempt 相同测量可共享物理内容，逻辑身份和各自指标仍独立。
2. **同库批次压缩值得原型验证**：SQLite 保留查询必需窄字段/索引，完整不可变事实按批存压缩块。现有 PyArrow 可提供类型化列批和成熟压缩；必须验证随机下钻/分页、块大小、CPU、写入和取消耐久性。不要在每个指标上建立一行导致索引与行头膨胀，也不要为每条 request 建压缩器。
3. **长期容量必须算账**：5000 req/s × 7天 = 30.24亿请求。即使每请求压到100字节，一周也有302.4GB；500字节为1.512TB，尚未计算索引/WAL。无损全明细只能降低系数，不能保证恒定大小。
4. **周级保留模式是产品契约**：周期精确计数/汇总、近似分位数、请求采样或仅保留最近明细可以控制增长，但会改变可重算和全量下钻能力。现有“核心事实不丢失”边界内不能静默采用；必须把保留模式、保留截止与不可用原因保存到结果中并显式决策。
5. **导出格式不替代事实语义**：换 CSV/JSONL/Parquet 或另进程，只改变布局和执行成本，不能单独解决长期全量数量增长。当前单 SQLite 权威要求下，可以改变内部布局而无需先引入外部数据库。

本次没有运行这些工具的同条件压测，不能声称它们的 bytes/request、CPU 或耐久性更优，也不能承诺压缩比例。
