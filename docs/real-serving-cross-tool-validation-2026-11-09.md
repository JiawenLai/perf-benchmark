# perf-benchmark 跨工具实机验证汇总

截至 2026-11-09。覆盖 Windows Docker 上的 Qwen3.5-4B，对照 AgentX 官方回放、独立 AIPerf、AISBench、原生 vLLM bench，以及重构前的 perf-benchmark 0.3.2。

> 可点击的报告链接指向仓库中的历史记录。脚注给出本地报告及原始证据的仓库相对路径，需要对应的本地实验产物。

## 验收概览

| 对照项 | 验证范围 | 结论 |
| --- | --- | --- |
| AgentX 官方 AIPerf 回放 | SGLang，每工具 81 条，C4 | 最终配对通过。绝对发流、实际入队和首次调度核验通过。历史 +605 ms TTFT、+1.404 ms/token TPOT 未复现，原始原因未定位 |
| AISBench | SGLang、vLLM，随机和共享前缀，各 128 条，C8 | 四组通过对齐门槛。平均 TTFT 差绝对值最大 11.497 ms，平均 TPOT 差绝对值最大 0.1409 ms/token |
| 独立 AIPerf | SGLang、vLLM，随机和 GSM8K，C1/C4，各两轮 | 16 个 AIPerf 组共 256 条完成，通过完整性检查。输出率保留各工具原生分母，配对相对差绝对值最大 6.67% |
| 原生 vLLM bench | vLLM 随机，每工具 128 条，C8 | 最终配对通过。请求参数数字编码对齐后，平均 TTFT 差 +34.189 ms，差值主要位于服务端 |
| SWE-Bench OpenAI 新旧版本 | vLLM，32 条 C4 基线，以及 C8 各 1,200 秒 | C4 输出吞吐 −3.41%。C8 固定窗口 −0.39%，含排空 +1.21%，上一轮降幅未复现。C8 保留 1 条 502 |

## 共同计量和读表规则

- 受控配对的 TTFT 从中继实际发流算到首个有效 SSE 输出。TPOT 取首末输出间隔除以服务端 `completion_tokens - 1`。P95 用线性插值，表中 P95 差为双方各自 P95 相减。11 月跨工具闸门以请求头发出为起点，SWE-Bench 中继以正文发出为起点。
- 统一 SSE 复算、原生客户端报表、服务端阶段时间分列。固定时长吞吐只计截止前收到 `[DONE]` 的请求及对应 usage，含排空吞吐另算。样本、缓存条件和窗口按各轮保留。
- 11 月前期的独立公式审计覆盖 40 个 SQLite、1,236 个请求和 8,860 项数值检查，未发现正式结果与原始事实的计算不一致。该审计范围包含 TTFT、TPOT、token 总量和吞吐窗口。见公式复算及差距诊断[^local-1]。

## AgentX、AISBench 和原生 vLLM bench 最终受控对照

同一 Windows 主机、RTX 4070 Ti SUPER 16 GB、Qwen3.5-4B。每个工具开跑前启动新服务进程。AISBench 和原生 vLLM bench 对齐请求正文、服务 usage、发流顺序与节奏。AgentX 进一步核对 SGLang 分词后原生入队顺序。下表差值均为 perf-benchmark 减参考工具。

| 参考工具与场景 | 每臂规模 | TTFT 均值差 / P95 差，ms | TPOT 均值差 / P95 差，ms/token |
| --- | --- | ---: | ---: |
| AgentX 官方 AIPerf，SGLang | 81，C4 | −71.007 / −67.236 | −0.0458 / −0.2644 |
| AISBench，SGLang 随机 | 128，C8 | +4.416 / −0.254 | +0.0476 / +0.0072 |
| AISBench，SGLang 共享前缀 | 128，C8 | +2.252 / −76.769 | +0.1409 / +0.5609 |
| AISBench，vLLM 随机 | 128，C8 | −11.497 / −12.796 | −0.0176 / −0.1011 |
| AISBench，vLLM 长共享前缀 | 128，C8 | −8.935 / −9.790 | −0.0866 / −0.7424 |
| 原生 vLLM bench，vLLM 随机 | 128，C8 | +34.189 / +32.353 | +0.0557 / +0.0968 |

- **AgentX** 两边各处理 2,954,414 输入和 24,377 输出 tokens。81 条原生入队顺序与 79 个首次调度分组完全一致，成对 ASGI 相对到达最大差为 12.032 ms，实际入队相对时点最大差为 0.100 ms。原生排队均值差和 P95 差分别为 −44.384 ms 和 −57.618 ms。早期 +605.356 ms TTFT 和 +1.4037 ms/token TPOT 已定位到当时的服务端区间，缺少该轮 scheduler 分阶段证据，最终复测未复现。见最终绝对发流验收[^local-2]、SGLang 分阶段追查[^local-3]、实际入队顺序对齐[^local-4]和实际入队节奏复测[^local-5]。
- **AISBench** 四组均逐条核对正文、usage 与 ASGI 到达顺序。随机组实际缓存命中为零。共享前缀组按同样方式预热后，SGLang 双方各命中 31,488 / 65,536 tokens（48.05%），vLLM 双方各命中 337,920 / 393,216（85.94%）。早期 SGLang 共享前缀首批约 11.7 秒等待未复现，原始原因未定位。另有一次 vLLM 长前缀运行遇到 Mac 维护睡眠，服务端完成 87 条，客户端落盘 79 条。该次失败保留，保持唤醒的复测两边各成功 128 条。见统一发流复测[^local-6]、放大复测[^local-7]、早期等待取证[^local-8]和分阶段复测[^local-9]。
- **原生 vLLM bench** 最终统一 `temperature: 0.0`，按输出上限字段别名归一化后 128 条正文摘要逐条匹配。两边各 67,124 输入和 8,192 输出 tokens。prefix cache 开启，实际命中为零。成对 ASGI 相对到达最大差 2.481 ms，ASGI 到首输出均值差 +34.195 ms，几乎覆盖统一 TTFT 均值差。早期 C4 首批专项关闭了 prefix cache，仍观察到服务驻留区间差异，未进一步定位到服务内的单一阶段。早期原生 C8 放大组记录输出吞吐 338.1561 / 338.8349 tok/s（perf / 原生），保留各自原生窗口。见数字编码验收[^local-2]、早期原生对照[^local-7]和首批分阶段诊断[^local-10]。

## 独立 AIPerf 和早期 AgentX 报告

### 独立 AIPerf

10 月 28 日七工具矩阵分别使用 SGLang 和 vLLM。每引擎覆盖随机输入、GSM8K、C1/C4，各两轮，每轮 16 条。AIPerf 两引擎共 16 组、256 条全部完成，冻结 prompt 摘要匹配。该轮使用自然 EOS、输出上限 128、关闭 thinking、prefix cache 和 Observation。下表是各引擎八个配对的最小至最大差，延迟保留各自原生均值，输出率百分比以 AIPerf 为基准。

| 引擎 | TTFT 差，ms | TPOT 差，ms/token | 原生输出率相对差 |
| --- | ---: | ---: | ---: |
| SGLang | −13.250 至 +35.784 | −0.981 至 +0.099 | −1.99% 至 +6.67% |
| vLLM | −14.444 至 +25.566 | −0.114 至 +0.171 | −1.97% 至 +0.50% |

最大输出率差发生在 SGLang 随机 C1 第一轮，perf-benchmark 65.918 tok/s，AIPerf 61.797 tok/s。该数值保留各自原生吞吐分母。矩阵中的其他工具和未通过完整性、EOS 对齐的组按原报告保留。见[七工具总表与遗留事项](../benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md)、[SGLang 逐组报告](../benchmarks/real_serving_validation_2026_10_28/sglang_seven_tool_results.md)、[vLLM 逐组报告](../benchmarks/real_serving_validation_2026_10_28/vllm_seven_tool_results.md)和[原生输出策略核验](../benchmarks/real_serving_validation_2026_10_28/native_output_policy_findings.md)。

### AgentX 官方 Harness 的有限回放和 20 秒诊断

10 月 28 日独立专项采用 AgentX Harness 1.0.7、显式 sonnet 语料和冻结因果前缀。SGLang 与 vLLM 各做两轮有限回放，每轮两边各成功 6 条，服务 usage 均为 88,876 输入和 552 输出 tokens。SGLang 的 perf−官方平均 TTFT 差为 +9.488 / +6.893 ms，vLLM 为 −5.306 / −25.941 ms。20 秒 replay 中，官方每轮完成 4 条并取消 1 条，重构版每轮完成 8 条且含排空。根抽样与截止政策导致成功请求集合和原生 TPS 分母不同。见[早期 SGLang 专项](../benchmarks/real_serving_validation_2026_10_28/agentx_findings.md)和[早期 vLLM 专项](../benchmarks/real_serving_validation_2026_10_28/agentx_vllm_findings.md)。

离线官方重建证据还区分了修复前的正文和等待行为差异、修复后的指定数据复核，以及官方 CLI 默认 coding 与显式 sonnet 的语料范围。见[修复前重建核验](research/agentx-official-reconstruction-parity-2026-10-27.md)和[AgentX 1.0.7 对齐验证](research/agentx-1.0.7-alignment-validation-2026-10-27.md)。

## SWE-Bench OpenAI 与 0.3.2

两版使用同一 Windows 上的 vLLM 镜像 `befccf0e7e40` 和 Qwen3.5-4B，服务上下文 65,536 tokens，prefix cache 开启，开跑前各自冷启动并核对计数归零。原数据 9,600 条、575 个用户组，9,592 条含非首位 `system`。两版共用服务端兼容模板及 `qwen3_xml` 工具调用解析器，保持原消息和工具定义，逐条输出上限按记录 `usage.completion_tokens` 对齐。旧版使用 `--per-user-replay`，重构版使用 `session-closed-loop`。

### C4 基线

8 个完整四轮用户组、每版成功 32/32。解析后的正文和逐条输入、输出、缓存 token 数相同。两边各有 416,185 输入、7,706 输出、343,728 缓存命中 tokens。

| 共同口径 | 0.3.2 | 重构版 | 重构版减 0.3.2 |
| --- | ---: | ---: | ---: |
| TTFT 均值 / P95 | 717.56 / 3,575.05 ms | 753.65 / 3,457.44 ms | +36.09 / −117.61 ms |
| TPOT 均值 / P95 | 19.68 / 24.70 ms | 19.42 / 24.96 ms | −0.25 / +0.25 ms |
| 含排空的输出吞吐 | 148.80 tok/s | 143.73 tok/s | −3.41% |
| 从首发到排空完成 | 51.788 s | 53.614 s | +1.826 s |

旧版尾段有 2 对同用户请求重叠，重构版严格按 Session 串行。尾部用户 07 第 4 轮在重构版晚发 3.532 秒，是这组排空跨度差异的直接观测。vLLM 自身平均首 token 时间差为 +36.37 ms，与中继 TTFT 差接近。两版原生 P95 分别使用线性插值与离散分位数，原生 TPOT 还存在 `[DONE]` 与最后输出事件的终点差。见32 条完整报告[^local-11]和共同口径数据[^local-12]。

### C8 各 1,200 秒

按每轮输入加记录输出不超过 49,152 tokens 的保守上限筛选，447 个完整用户组、4,894 条符合条件。本轮冻结其中 324 组、2,610 条，单轮最大 44,188 tokens。两版使用同一清单，各从原生发压起点计 1,200 秒。峰值在途均为 8，到点后停止新发并排空。实际发出 257 / 259 条，共有 256 条正文一致、255 条两边均成功，247 条两边均在截止前完成。

| 共同口径 | 0.3.2 | 重构版 | 重构版减 0.3.2 |
| --- | ---: | ---: | ---: |
| 固定窗口完成 | 249 | 250 | +1 |
| 到点后完成 | 8 | 8 | 0 |
| 请求失败 | 0 | 1 | +1 |
| 固定窗口请求吞吐 | 0.20750 req/s | 0.20833 req/s | +0.40% |
| 固定窗口输出吞吐 | 52.87 tok/s | 52.67 tok/s | −0.39% |
| 含排空的输出吞吐 | 53.02 tok/s | 53.66 tok/s | +1.21% |
| 配对 TTFT 均值 / P95 | 29.201 / 50.897 s | 28.831 / 50.972 s | −369.19 / +75.50 ms |
| 配对 TPOT 均值 / P95 | 39.79 / 87.41 ms | 42.35 / 99.40 ms | +2.56 / +11.99 ms |

延迟仅统计 247 条窗口内同正文、同成功结果的请求。两边逐条输入和输出用量一致，各为 6,032,740 输入和 62,889 输出 tokens。缓存命中有 96 条不同，配对合计 990,000 / 963,600 tokens。两版都未出现同用户并发重叠。vLLM 平均排队为 24.677 / 24.302 秒，平均 prefill 为 3.917 / 3.837 秒，平均 token 间隔为 35.38 / 36.26 ms。TTFT 主要由服务端排队构成，TPOT 尾部仍有差异，单轮数据无法分别量化发流顺序、缓存命中和批次组合的影响。

重构版有一条上游连接在响应头前断开，中继返回 502，正式 Run 退出码为 1。后续请求仍执行到 `duration_elapsed`，SQLite 和 Parquet 均保留失败记录。实际请求集合存在差异，固定窗口吞吐统计各自全部完成请求，配对延迟限定为共同集合。见完整放大报告[^local-13]、筛选汇总[^local-14]、共同口径数据[^local-15]和运行、重启与恢复记录[^local-16]。

### 修复和范围

SWE-Bench 初跑发现两处独立问题。服务端未启用自动工具选择，旧版请求收到 HTTP 400。重构版 SQLite Saver 对已编码的 Run `evidence` JSON 重复应用单个字符串的 4,096 字符限制，导致写入中止。补齐 vLLM 工具调用配置后，用 `501c241da` 加本地 Saver 修复的测试构建复测，32 条配对成功，90 项 Saver 测试通过。全量测试与实机写入同时运行时有 4 项 Parquet 封存测试失败，实机退出后均通过。见首轮与修复验证[^local-11]。

全量 9,600 条未在该 Windows 配置上验收。9 个长样本经实际 Qwen 分词后，仅输入就达到 137,008 至 154,012 tokens，超过 65,536 上限。C8 结论覆盖已筛选负载的一组对照。两轮实验容器和恢复任务已清理，两个原 BGE 容器均恢复，四个健康与模型端点返回 HTTP 200。

## 其他历史报告

- 11 月初始实机矩阵[^local-17]、放大复测[^local-7]与分阶段诊断[^local-10]保留早期原生报表、异常和控制变化。
- [10 月 28 日 Windows 实机总报告](../benchmarks/real_serving_validation_2026_10_28/RESULTS.md)包含七工具矩阵、独立缓存验证及未决问题。场景和资格以对应逐组报告为准。
- [10 月 13 日六工具 Mock](research/cross-tool-mock-accuracy-2026-10-13.md)记录 TTFT、E2E、usage 处理与窗口单位核查。[同日 Ollama 实测](research/ollama-six-tool-1k-256-2026-10-13.md)在 Qwen3.5 0.8B、随机 1K/256、C1/C2/C4/C8 下完成 24/24 组。两份报告使用各自的服务与统计口径。

[^local-1]: 本地证据 `benchmarks/real_serving_validation_2026_11_05/DIAGNOSIS.md`
[^local-2]: 本地证据 `benchmarks/real_serving_validation_2026_11_05/partial_close/RESULTS.md`
[^local-3]: 本地证据 `benchmarks/real_serving_validation_2026_11_05/agentx_engine/RESULTS.md`
[^local-4]: 本地证据 `benchmarks/real_serving_validation_2026_11_05/agentx_enqueue/RESULTS.md`
[^local-5]: 本地证据 `benchmarks/real_serving_validation_2026_11_05/agentx_cadence/RESULTS.md`
[^local-6]: 本地证据 `benchmarks/real_serving_validation_2026_11_05/aligned_retest/RESULTS.md`
[^local-7]: 本地证据 `benchmarks/real_serving_validation_2026_11_05/scale_retest/RESULTS.md`
[^local-8]: 本地证据 `benchmarks/real_serving_validation_2026_11_05/DIAGNOSIS_AISBENCH.md`
[^local-9]: 本地证据 `benchmarks/real_serving_validation_2026_11_05/phase_diagnosis/RETEST_AIS.md`
[^local-10]: 本地证据 `benchmarks/real_serving_validation_2026_11_05/phase_diagnosis/RESULTS.md`
[^local-11]: 本地证据 `.scratch/swe-openai-032-validation/RESULTS.md`
[^local-12]: 本地证据 `.scratch/swe-openai-032-validation/run-02/comparison.json`
[^local-13]: 本地证据 `.scratch/swe-openai-032-validation/scale-1200/RESULTS.md`
[^local-14]: 本地证据 `.scratch/swe-openai-032-validation/scale-1200/screening.json`
[^local-15]: 本地证据 `.scratch/swe-openai-032-validation/scale-1200/live-01/comparison.json`
[^local-16]: 本地证据 `.scratch/swe-openai-032-validation/scale-1200/live-01/controller.jsonl`
[^local-17]: 本地证据 `benchmarks/real_serving_validation_2026_11_05/RESULTS.md`
