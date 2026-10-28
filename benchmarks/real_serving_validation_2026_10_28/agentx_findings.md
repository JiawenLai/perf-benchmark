# AgentX 真实 SGLang 对照：正文、请求事实与指标边界

2026-10-28。目标为 `Qwen3.5-4B`、32,768 上下文、SGLang radix cache 关闭。此次验证未修改原官方代码或指标公式。

## 已证实的结论

在显式 sonnet 语料、同一真实源前缀、同一完整 messages、相同输出预算、thinking 关闭及一个 HTTP 在途的 finite6 对照中，两轮两工具均成功完成 6 请求、88,876 实际输入 tokens、552 实际输出 tokens。逐源 server usage 相同，请求顺序相同。原官方实际发送的全部 payload canonical hash 与冻结原官方 runtime oracle/本工具请求构造结果一致。

此次没有发现 TTFT、内容延迟或 token 归一化 ITL 的公式错误。20 秒 replay 的原生 TPS 相差较大，但其图抽样、截止处理、成功请求集合和观测分母均不同；该结果不能证明某个客户端更快，也不能仅凭 `agentx` 名称判定公式错误。

已发现并修正两处历史文档错误：旧离线参照显式构造原官方 `PromptGenerator`，证明的是 Shakespeare/sonnet 分支；原官方 CLI Weka 默认实际为 coding。本工具当前固定 Shakespeare 语料，未证明与 CLI 默认 coding 正文等价。150/150 离线一致性证据保留并限定范围。

## 版本和负载

- 原官方 AgentX Harness 1.0.7：`0f885254c30522e58b601848ca70d5bed1662694`，独立 Python 环境，checkout 干净。设置 `PYTHONPATH` 导入该原始 checkout；控制台的 AIPerf 0.12.0 是其基础包版本。
- 源数据为真实 `semianalysisai/cc-traces-weka-062126-256k`，revision `8fecd2fc56694469f758f0afbbb6335ad3043740`。
- 选择三个因果闭合的无分叉前缀：根 `7ff48...` 第一请求；根 `f4a112...` 前四请求；根 `61c4d4...` 第一请求。它们不是三个完整原图。原请求对象、正文重建规则、hash、think time、输出预算均保留。
- 两边温度 0、`ignore_eos=true`、`enable_thinking=false`；无随机 marker。输出预算依次为 25、19、69、180、234、25。
- 远端 `/v1/tokenize` 对实际 messages 的计数为 396、396、28,942、29,144、29,538、460，各自加原输出预算均小于 32,768；实际服务 usage 与此一致。没有用本地 tokenizer 估算替代服务计数。
- 有限序列固定为 official→ours、ours→official 两轮；随后同样顺序进行两轮 20 秒 replay。每个工具每种模式仅两轮，不选最好结果。额外一次官方 finite6 仅验证 sonnet 单变量假设，不混入正式两轮。

## finite：同完成负载

表中 official 为原生 `time_to_first_token / inter_token_latency / output_token_throughput`，本工具为正式 Reader `ttft / tpot / workload_completion`。TTFT 均转为 ms；TPS 均保留原生观测窗口。

| 轮次 | 工具 | 成功数 | 输入 / 输出 tokens | TTFT 均值 ms | token ITL 均值 ms | 原生 TPS |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1 AB | official | 6 | 88,876 / 552 | 2055.329 | 16.401 | 24.284 |
| 1 AB | ours | 6 | 88,876 / 552 | 2064.817 | 16.367 | 24.234 |
| 2 BA | ours | 6 | 88,876 / 552 | 2062.453 | 16.668 | 24.130 |
| 2 BA | official | 6 | 88,876 / 552 | 2055.560 | 16.440 | 24.266 |

两轮都是一个 HTTP 在途。原始完成依赖间隔 695 / 364 ms，official HTTP 结束至下一请求开始分别约 696.111 / 364.095 ms、695.140 / 364.409 ms；本工具为 699.585 / 367.716 ms、699.821 / 368.685 ms。额外数毫秒包含各客户端调度和前一请求收尾；该小样本不能据此判性能回归。

official 原生 TPS 分母为 phase `requests_end_ns - start_ns` 窗口 22.731312 / 22.748331 秒，其 `benchmark_duration` 内容端点跨度另为 22.728136448 / 22.745979904 秒。两者不是完全同一字段；日志中的 `baseline_*` 又相差数十微秒，均保留且不互相代替。本工具内容跨度诊断为 22.772226958 / 22.873623166 秒，重算 TPS 24.240054 / 24.132600；诊断值没有替代正式 `workload_completion`。

## replay：相同源池，不同 population 和停止政策

| 轮次 | 工具 | 成功 / 取消 | 已成功输出 tokens | 原生吞吐分母 s | 原生 TPS |
| --- | --- | ---: | ---: | ---: | ---: |
| 1 AB | official | 4 / 1 | 293 | 20.002596 | 14.648099 |
| 1 AB | ours | 8 / 0 | 602 | 23.719201 | 25.380282 |
| 2 BA | ours | 8 / 0 | 602 | 23.778847583 | 25.316618 |
| 2 BA | official | 4 / 1 | 293 | 20.003793 | 14.647222 |

本工具 TPS 取 `agentx_profiling/agentx_output_token_throughput`。取消数来自原官方原生 `PhaseRecordsStats` 日志；官方每请求导出只保留四条成功记录，不能把取消请求的缺失 usage 填零。官方原生 `benchmark_duration` 分别仅 14.095366656 / 13.990359296 秒；TPS 实际使用显式 phase observation window，不能误用该内容跨度字段验算。

有两个独立原因：

1. 本工具 `PreparedCorpus.graph_stream()` 在 `streaming.py:751` 使用 `random.Random(seed).choice(sources)` 有放回抽样，实际根顺序 C、A、A、C、B。原官方冻结配置 `sampling: sequential`，其 `SequentialSampler` 按 A、B 顺序运行。相同 seed 不代表相同抽样算法或结果。
2. 原官方配置的截止宽限为默认零，20 秒取消在途第五请求。其原生日志记录 `timeout_triggered=True`、`grace_period_timeout_triggered=True`。本工具 20 秒停止新树后完成在途工作，正式观测窗口包含 3.719 / 3.779 秒 drain。

公共源实际 usage 仍逐条一致。以上差异解释了请求计数、输出分子和窗口分母；不能把原生 TPS 比值描述为工具性能收益。

## 公式审计与 bug 判定

- 原官方 `TTFTMetric`：首个有效输出时间减请求开始；本工具 `ttft` 同边界，公开单位为秒。双方读取原始 bytes 后立即记录时间，解析和保存不进入时间点。
- 原官方 `RequestLatencyMetric`：末个有效内容输出减请求开始，对应本工具 `time_to_last_output`，不对应包含协议尾部的 `e2e`。
- 原官方 `InterTokenLatencyMetric`：`(last_content - first_content)/(completion_tokens - 1)`，对应本工具 `tpot` 和 `agentx_request_itl`。通用 `itl` 是输出事件间隔分布；事件不保证等于 token，不可直接比较。
- 原官方 `MetricResultsDict.observation_duration()` 优先使用显式窗口起止，否则使用 `BenchmarkDuration`；原生 TPS 按该窗口除以原生成功输出总数。
- 本工具 `standard/agentx.py:71-80` 使用可靠 profiling 起止事实，统计 profiling 成功请求的完整 usage，包含 drain。`docs/production-traces.md:157-158` 已明确这个合同。本次每轮 `602 / 正式窗口时长` 精确重现正式 TPS，没有发现该合同内的算术 bug。它不等于原官方截止取消政策下的原生 TPS。
- 最小同事实离线 oracle：请求始于 1.0s，首输出 1.2s、末输出 1.8s、HTTP 结束 2.0s；4 tokens、2 output events。原官方和本工具均得 TTFT 200ms、内容延迟 800ms、token ITL 200ms；本工具 event ITL 600ms、E2E 1000ms、drain 200ms，清楚区分事件与 token/协议结束。

此次新增修复为文档范围纠正及验证脚本实际 payload 守卫，没有改变生产执行或指标。后续若验收目标是官方成绩等价，应单独定义并对齐 corpus、图抽样、场景锁、900 秒窗口、截止/取消、预热和成功/取消资格；不能静默改变当前指标或用一次短回放声称官方场景通过。

## 原始证据与重复运行入口

证据基目录：仓库 `.scratch/real-serving-2026-10-28/`。

- `agentx-safe-chain-sonnet-ready/`：冻结源前缀、原对象/hash、原官方 reference、两边 configs、runtime/公式 oracle、服务 tokenize 计数。`manifest.json` 记 sonnet 单变量、源 tokenizer/corpus 指纹与版本。
- `agentx-sglang-sonnet-probe/`：唯一一次 hypothesis probe，官方实际 payload 6/6 相同。
- `agentx-sglang-sonnet-paired/`：完整固定八 Run；`runs.json` 保存版本、命令、配置hash、开始/结束及状态。每次 official 原生 `native/` 和 `actual-payload-audit.json`，每次本工具 `result.sqlite`、封存 Parquet 与同源 `formal-facts.json` 均保留。
- `comparison-analysis.json`：离线正式事实投影、每请求 usage/身份/计时、两边时间线、峰值在途、原生分母与 phase cancel 事实；不构造另一套正式 Run 指标。
- `agentx-sglang/non-equivalence-postmortem.json`：旧 coding-vs-sonnet 运行全部保留且明确无效。中止时已有的本工具 Reader 结果另存 `post-stop-formal-facts.json`，没有修改原中断 `runs.json`。
- 结束时 `final-metrics.txt` 显示运行和排队请求均为零，推理窗口已释放。

离线重算（不发 HTTP）：

```bash
uv run --no-sync python benchmarks/real_serving_validation_2026_10_28/agentx_analyze_pair.py \
  --results .scratch/real-serving-2026-10-28/agentx-sglang-sonnet-paired
```

真实运行只在主代理分配的独占窗口执行 `agentx_run_pair.py`；脚本拒绝覆盖已有结果，每次官方运行后核验实际 raw payload hash，首个失败即停止。vLLM 阶段已核验该服务的 tokenize 路由和部署条件，并完成相同冻结正文的八组对照，结果单列于 [vLLM AgentX 专项](agentx_vllm_findings.md)；本页数值仅属于 SGLang。
