# 真实失败事实审计与空均值修复归属

输入：.scratch/real-serving-2026-10-28/normalization-sglang-ready/formal-evidence.json。
输出：.scratch/real-serving-2026-10-28/failed-facts-audit/report.json。

审计了 embedding、openai-messages、rerank 三个 HTTP400，以及 openai-responses 的 HTTP200/IncompleteResponse，共四个真实失败 Run。295 项事实检查通过，另发现八处空成功人口 token mean 发布为 available0。没有修改原生结果，也没有追加 HTTP。

## 正确保留的事实

- Attempt 与最终 Turn 的失败状态、HTTP 状态、usage、request measurements 一致。HTTP400 origin=service；Responses 现合同记录 protocol/IncompleteResponse，原因丢失与分类另见专门复核。
- HTTP400 usage={}；请求 input/output tokens 均 unavailable/usage_not_reported，未被补零。无输出事件的 TTFT/TPOT 保留 no_output_events/insufficient_output_events；非流式为 non_streaming_response。
- Responses 失败仍保留 prompt75/output30/cached0/total105。其 E2E 和首 reasoning 输出事件 TTFT 与整数 ns 一致。正式 TTFT source=protocol_output_event、available；architecture.md:248-254、261、289-293 明确把 reasoning/tool 事件纳入该定义。它不是可见文本 token TTFT。TPOT/prefill/decode 均 unavailable/non_text_output。
- Turn ITL mean 仅核对首尾事件跨度除以事件间隔数，未把事件数当 token，未恢复原始间隔、标准差或分位数。
- 每个 Trial admitted1/failed1/succeeded0/cancelled0，成功率、取消率与人口一致。workload_rps=0 只数成功完成；completed_rps=1/window_duration 数实际终态完成。
- 成功人口的延迟分布 n0/am=None；am 的 statistic_metadata 为 unavailable/no_samples。distribution 顶层 available 包含可用计数统计，不能据此说 am 可用。
- token totals=0 是空成功完成 cohort 的和，不是把失败请求的未知 usage 改零。失败请求原有 usage 仍保留。

## 确认的问题

四个 Trial 的 mean_input_tokens 和 mean_output_tokens 都是 value0、tokens/request、available、source=server_usage。但成功 request-start cohort 为空，没有均值分母；空和可以为零，空样本均值不能称为观测零。

归属：perf_benchmark/plugins/metrics/standard/distribution_calculations.py：

- _add_token_scalars:240-247、249-256 在 started_succeeded=0 时明确选择 0.0。
- 发布循环:277-288 根据非 None 判 available，并附 server_usage。
- _usage_totals:204-218 的空成功人口 (0,0) 可保留，不应为均值问题改变 sums/throughput 的既有合同。

catalog 声明单位 tokens/request，architecture.md:301 声明每请求统计使用 request-start cohort。旧 v3 baseline 快照也有零均值，但实现和快照不是正确统计定义的证据。

## 最小修复

两个 mean 只在成功人口非空、usage 完整时计算；无成功样本返回 None/unavailable/no_samples/source=None，与同人口延迟均值一致。有成功但缺 usage 继续 usage_not_reported。保持空成功人口总和及工作量吞吐为零，保留失败 Attempt/Turn usage 和时钟，不扩大为“所有零值不可用”。

冻结窗口释放后，回归已进入 tests/metrics/test_token_means.py，通过生产 MetricsRuntime 重放真实模式 typed facts：全失败缺 usage、全失败已观测75/30、混合成功/失败、成功缺 usage、成功明确报告零。目标红2失败/6通过→8通过，验证没有分母时不可用、失败 usage 保留、真实零仍 available0。完整metrics181通过，最终全量2954通过；合同现为standard-window-v13，旧v12结果不重写。

## 限制

这四个 Run 没有非零取消或混合成功/失败，不能称这些路径已真实服务验收。速率算术使用正式 window_duration，未独立重载窗口端点。首轮 Responses reason 未保存，不能回写为后来探针的原因。没有恢复 ITL 原间隔或分位数。terminalbench_traj 首轮没有可靠执行 Attempt 导出，明确排除，不虚构 HTTP 失败记录。
