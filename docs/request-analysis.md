# 离线请求分析与外部证据

## 回答质量与请求事实

回答质量是可选的独立检查。主开关关闭时没有质量事实，不能将空结果解释为全部通过。开启后每个已提交 Attempt 对每个启用检查器产生预期项；正式质量事实保留 `pass`、`fail`、`inconclusive`、`not_applicable`、`error`、完整性、固定原因码与已检查字符数。未提交检查事实显示为 missing；无法与已提交 Attempt 匹配的事实显示为 unmatched。重试的 Attempt 分别计数，不以最终 Turn 隐藏失败或取消的执行。`no_text`、部分回答、捕获或 judge 错误都保留对应的不适用、无法判定或错误状态。

请求详情的质量区通过 Results 服务读取独立分页事实，不读取或保存回答正文。HTTP 请求成功率、场景判定与质量检查状态独立；质量不通过不改写请求事实或 TTFT、ITL、TPOT、E2E 公式。质量摘要可长期读取，逐 Attempt 明细遵守现有七天请求明细保留期。接口与 Grafana 查询见[Grafana 指标访问](grafana-metric-access.md#回答质量独立于性能指标目录)。

此入口回答“哪些请求慢、有什么共同特征、同期可以核对什么证据”。它不自动判定根因，
不需要 Trace 采样、Grafana、GPU 或引擎内部 Span。SQLite 是正式结果的唯一持久化来源。
报告中的正式分位数来自 SQLite。`grafana_url` 只增加可选诊断跳转；Grafana 面板上的 `histogram_quantile` 分位数不是验收数字。

## 使用

运行配置选择完整的 HTML Exporter：

```yaml
pipeline:
  exporter:
    plugins:
      - plugin: html
        settings:
          output: results/report.html
          grafana_url: http://localhost:3000
```

`output` 相对于配置的 base directory；`grafana_url` 可省略。其余七个 Stage 保持原配置。
运行结束由 Exporter Host 登记 `report` artifact。Console 和 HTML 分别是独立 Exporter。
已有终态数据库可以重新生成：

```bash
uv run perf-benchmark report results/run.db --output results/report.html
uv run perf-benchmark report results/run.db --output results/report.html --grafana-url http://localhost:3000
```

直接用浏览器打开 HTML。页面内嵌样式、逻辑、正式汇总、分组统计和趋势，不加载 CDN；外部证据链接才需要网络。
输出先写临时文件，读取和渲染全部成功后原子替换。禁止输出路径覆盖数据库。
运行中的 Run 不能生成此离线终态报告。读取器要求 SQLite schema 24 和测量契约 `standard-window-v14`，版本不匹配时立即拒绝读取，不执行迁移。[SQLite 结果库版本定义](../perf_benchmark/plugins/saver/sqlite/schema.py)

## 数据来源与口径

| 字段 | 来源 / 语义 |
| --- | --- |
| estimated_input_tokens、reference_output_tokens | 原有 Normalization 估算或数据集声明；不修改原公式 |
| prompt_tokens、completion_tokens | 服务端响应 usage；缺失保留未知，不拿估算值补入实测分组 |
| cached_tokens | 服务端 usage.prompt_tokens_details；零是已报告未命中，正数是已报告命中，缺失是未知 |
| message_count | 实际发送的 messages 数量 |
| history_message_count | snapshot 最后一个 user 之前的非 system/developer 消息数；recorded/live 为实际拼接历史的消息数；没有可识别 user 时未知 |
| tool_count | 请求 tools 数量；不把 tool arguments 长度算成消息文本 |
| text_chars | messages 的 content 字符串和 text/input_text/output_text parts 的 Unicode 字符数；不统计图片、音频、reasoning、tool arguments 或 JSON 包装 |
| system_chars、developer_chars | 对应角色的上述文本字符数，两个角色分别记录 |
| system_tokens_estimate、developer_tokens_estimate | 公共本地 tokenizer 对对应角色文本的批量估算，无特殊 tokens；不是服务端 chat template 的精确贡献 |
| tokenizer_fingerprint | 公共 ModelTokenizer 文件及模板/选项指纹；未配置 tokenizer 的非空角色文本估算为未知，空内容计零 |
| body_bytes | PreparedBody 实际发送长度，含 JSON 包装和参数，不是网络包或 TLS 字节数 |
| model、stream、temperature、top_p、max_tokens | Executor 合并 Trial 参数后实际发出的值；未显式指定的温度/top_p 为未知，不猜服务端默认值 |
| context_mode | snapshot / recorded / live |
| cache_isolation | disabled / salt_sent / first_turn_prefix_sent；记录客户端未隔离、已发送盐或已注入 marker，不证明服务端缓存隔离或命中；与配置的 none / salt / first_turn_prefix 对应 |

画像只保存类型化、无正文摘要。静态画像在 Normalization 的准备线程计算，角色 tokens 与既有
输入/输出 token 计划共用一次批量调用。recorded 历史使用准备摘要；live 仅对新产生的 continuation
在线程中生成一次轻量摘要，随后复用当前 Session 的摘要，不在收流路径重新 tokenize 完整历史。
结束后释放 continuation。其他协议和未提供画像的扩展 Normalization 仍能执行，相应字段为未知。

Executor 的 `TurnRequestFacts.profile` 关联每次 Attempt，Engine 应用事实，Metrics 和 Saver 保存
不可变结果；Turn 使用最终 Attempt。失败/取消、重试和场景判定仍保留原语义。计时不含后续摘要、
解析、Hook 或数据库延迟。数据库和报告均不保存请求/响应正文；报告额外排除原始异常和任意 metadata。

请求切片的 ITL Mean 来自正式 Metrics 保存的单个最终 Turn 输出事件间隔算术均值（`itl.am`，ms），
不是每 token 延迟；同一接收时间的两个输出事件可以产生零间隔。失败/取消请求显示已观测部分，
仍按请求状态排除在成功请求汇总之外。旧结果未保存单请求 ITL 时显示“未记录”，不回填或重写归档。
缓存 Token 继续直接使用服务端 usage，未上报与已上报零命中分开展示。

## 页面与统计

1. 正式结果显示 Run/Trial 指标、状态和 usage/缓存覆盖率；各统计窗口保留自身可用性和原因。
2. 固定分组显示 TTFT、TPOT、E2E 的均值及 p50/p95/p99。长度分为零、二次幂区间、
   `[1073741824,infinity)` 和 unknown；缓存分为 reported_miss / reported_hit / unknown。
   支持输入、输出、system 估算、缓存单轴及输入×输出、输入×缓存。
3. 请求详情保存在关联 SQLite 中；通过 `perf-benchmark results serve --root 数据库目录` 和
   `perf-benchmark tui --url 服务地址` 分页查看。静态报告不嵌入全量请求，不自动启动服务。
4. 外部证据保留 Run UTC 范围、服务/GPU 目标和 Grafana 入口；请求 Trace 详情由结果服务提供。
5. 已完成的 `sweep.values` Run 在同一 HTML 的 `#pareto` 增加 Pareto。横轴是 `decode_throughput.am`（tok/s，每用户），纵轴是 `workload_completion`（tok/s，总吞吐）。只把负载有效且 SLO 通过的点连成实线。该节不重算 TTFT、ITL、TPOT，也不合并多次 Run。

分组由 Standard Metrics 的 owner thread 用 DuckDB 计算，以成功最终 Turn 为指标样本，
按 request start 纳入既有窗口，复用现有指标值、公开单位与 `quantile_disc`，不平均分位数。
每组 `sample_count` 含窗口内已 started 的失败/取消请求，`eligible_sample_count` 为成功请求，
`valid_sample_count` 为该指标有效样本；缺失原因按成功但不可用的样本计数。
未 started 的 prepare 失败没有伪造 request-start 分组；状态与失败事实仍在报告/正式结果中。
非流式 TTFT/TPOT 保留 `non_streaming_response`，不会填零。

`GroupedMetricRecord` 是通用可靠结果记录；Saver 用原有 8192 队列和最多 100 条批次写入，
ResultReader 提供 `grouped_metrics` 和增量 `read_updates`。HTML 通过
`iter_summary_records` 有界读取正式汇总与趋势，不扫描请求变更来过滤出汇总。
浏览器只绘制已计算指标，不重新运行公式。报告大小仍会随时间桶和分组数增长。

## 外部系统责任和缺失数据

- Alloy 继续抓取服务 `/metrics` 和 DCGM 基础遥测。DCGM 为 5 秒粒度，没有新增 profiling counters。
- 服务版本可在 `observation.targets.engines[].version` 显式记录。面板显示配置版本、实例和 scrape age；
  真实版本需核对服务证据。未连接外部系统时报告明确标记数据覆盖未验证。
- 共享服务指标可能包含其他流量；Run label 表示关联，不能当成独占归属。核对节点、GPU UUID、
  实例、版本、UTC 时间和缺失区间后再作判断。5 秒 GPU 曲线不能还原单请求 CUDA 时间线。
- 客户端 Trace 只导出已持久化画像与 cached tokens 白名单；服务 tracing 由服务所有者开启。
  Trace 未采样或没有内部 Span，不影响汇总 HTML 和正式结果。
- GPU kernel 分析由环境所有者独立采集，使用 Nsight Systems 打开原始报告。核对采集实例与时间窗，
  并按引擎提供的关联证据下钻到请求。

## 受控验证流程

先固定模型/引擎版本、节点/GPU、模型参数和 tokenizer。复制同一负载，只改变一个因素：
输入长度、输出上限，或缓存条件。保持并发、速率、窗口、请求数、seed 和服务隔离条件可比。
分别查看正式结果、usage 覆盖和对应分组；不要预设某次变化必然更快。
对异常组下钻最终 Turn 和 Attempt，检查失败/重试、实际参数及实测/估算差异，再核对同时间的
客户端诊断、服务 metrics 与 DCGM。形成可证伪假设后，再改变单个因素进行新的正式压测。
一级证据不足时，可由环境所有者选择独立 GPU 诊断或引擎原生 tracing。

本地 mock 测试验证事实和计算，真实 vLLM/SGLang 的服务开销及问题归因须在环境提供后验证。
服务/DCGM 的关闭对照必须真正关闭服务端采集，不能只停止 Alloy 抓取。

本地结果、完整对照和未收口项目见 [验收记录](request-analysis-validation.md)。
