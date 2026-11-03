# AgentX 完整图与持续 replay：上下文与政策诚实

日期：2026-10-29。基线 tip `b8825c850ca8a8cbedb569dd06d878216de4c72d`（#106 之后的 master；父提交是 #107 RS-9 `00b8df98b9226353705a27b986b265bf50ce4094`）。Wave-2 Eng 顺序第 4 张，在 RS-1、RS-3、RS-9 之后。

这张卡只回答两件事：已发表的 AgentX 完整图有没有在 32768 上下文里通过；持续 replay 的采样、截止取消和 drain 是否已经一致到可以比较 tok/s。CLEAR 键是 `full_graph_and_replay`。`clear_means` 是 full-graph honesty + continuous replay policy honesty。Researchy CLEAR∥QA Mac 可以按本仓库的契约重跑。`clear_does_not_mean` 是 `short-chain=full-graph or 43/43`。CLEAR 也不是「人口不同的 tok/s 可以排名」。

锁与入口：

- 锁：`researchy/ac-lock-2026-10-29-rs10-agentx-fullgraph-replay.md`
- Notion：https://app.notion.com/p/40891aaf20ca81d29017fc378fae1688
- 对照表：`benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md`
- 汇总：`benchmarks/real_serving_validation_2026_10_28/RESULTS.md`
- 问题行：`researchy/real-serving-open-issues-map-2026-10-28.md`
- 当次采集：`RESULTS.md`、`agentx_findings.md`、`agentx_vllm_findings.md`、`normalization_results.md`

公式、单位和分母不在这张卡里改。2026-10-28 的对照表不改。ProtocolError 不放宽。Normalization 43/43 不在这张卡里宣称。

已发表摘要保持为：安全有限链通过；完整图峰值 149837/252709 超过 32768；持续 replay 双方采样/截止取消与 drain 不同。还缺的是：更大上下文与一致 replay 政策后才能比较持续吞吐；短链成功不代表完整图通过。

## 完整图：unsupported_context

服务上下文是 32768。两份完整归档图的 input+output 峰值是 149837 和 252709，两数都超过 32768。Normalization 里的写法是 252,709 / 149,837，是同一对峰值。Soft-OK 文案是 `unsupported_context`。这不是通过，也不是把失败涂绿。

`required_context` 指向能承载这两张归档图的更大上下文，下限是较大的那个峰值 252709。角色是 `required_not_measured`。它不带 tok/s，`full_graph_passed` 为 false。指出更大上下文，不等于已经在上面跑过完整图。

| 事实 | 已发表状态 | 是不是完整图通过 |
| --- | --- | --- |
| 峰值 149837 与 252709 | 超过 32768 | 否，`unsupported_context` |
| 安全有限链 | 双方 6/6，输入 88876，输出 552 | 否，只是有限链 |
| 根请求诊断 | index 0，输入估算 458，输出预算 20，协议诊断成功 | 否 |

有限链用的是三个因果闭合、无分叉的前缀，不是三个完整原图。SGLang 与 vLLM 各做了固定的 AB/BA，HTTP 峰值在途是 1。这是一条有限链对照，不是机群完整图。

调用方如果把短链、根诊断或 `full_graph_passed` 写成完整图通过，标签器拒绝。短链升级的理由是 `short_chain_is_not_full_graph`。直接宣称通过或另造峰值的理由是 `invented_full_graph_pass` / `invented_peaks`。涂绿的理由是 `painted_green`。拒绝不把这些写成通过。已发表标签仍是 `unsupported_context`。

窗口数字大于 252709 时，标签是 `required_context_unmeasured`：更大上下文这个指针仍然不是一次完整图通过。

## 持续 replay：政策不一致

两边用的是同一个源池，停止政策不同。

| 侧 | 采样 | 20 秒时做什么 |
| --- | --- | --- |
| 官方 | `sampling: sequential`，顺序 A、B | 宽限默认零，取消在途请求 |
| 本工具 | `random.Random(seed).choice` 有放回，观察到的根顺序 C、A、A、C、B | 停止发新树，然后 drain |

相同 seed 不是相同抽样。相同的「20 秒」标签不是相同调度。SGLang 专项里本工具 drain 写的是 3.719 / 3.779 秒。vLLM 专项写的是约 3.954/3.762 秒。官方侧是截止取消，不是同一段 drain。

已发表的原生 tok/s 因此来自不同人口和不同窗口。SGLang 汇总句是「官方约 14.65 tok/s 与本工具约 25.35 tok/s」，紧接着写明样本集合和窗口不同，不能据此宣称本工具更快。逐轮原值留在 `agentx_findings.md` 和 `agentx_vllm_findings.md` 的表里：官方每轮 4 成功 / 1 取消、输出 293；本工具每轮 8 成功、输出 602。标签器把这些行标成 `comparable: false`、`ranked: false`。它们是历史事实，不是排名。

没有同政策运行时，Soft-OK 是 `policy_mismatch`，同政策状态是 `not_yet_accepted`。调用方若把两边 tok/s 写成可比较、写出谁更快，或在政策不一致时附上 tok/s，标签器拒绝，理由是 `mismatched_tok_s_not_comparable`，并且不保留这些数。

以后若另有一次同政策记录，必须同时标明采样、截止取消和 drain 都一致，并且使用新的 run id，不能复用有限链目录名。精确十进制可以附在 `reverify` 里。`ranked` 仍是 false，已发表的 `policy_mismatch` 行不改写，已发表人口仍然不可比较。浮点会被拒绝。只打同政策旗、没有测量，仍是 `not_yet_accepted`。明确没有复现则是 `not_reproduced`，不补 tok/s。

## Normalization 43/43 不在这张卡里

这张卡不宣称 43/43。已发表的逐项证据是：

| 轮次 | 已发表计数 | 是不是 43/43 |
| --- | --- | --- |
| SGLang 原轮 | 37 成功、5 失败、1 完整图上下文不支持 | 否 |
| SGLang 最新逐项 | 39 项所选请求成功、3 项服务/模板限制、1 项完整图超上下文 | 否；不是重新跑完的一轮 43 项 |
| vLLM 原单轮 | 38 成功、4 失败、1 超上下文 | 否 |

AgentX 那一行仍是「不支持32k；根请求PASS」。根诊断成功不计完整图通过。调用方写成 43/43 会被拒绝，理由是 `normalization_43_of_43_forbidden`。诚实的否定句「不能说 43/43 全通过」不会被当成宣称通过。

## 服务没开时不补数

- 不传服务地址，或 `:30000` 连不上：`offline`，Soft-OK。不写 tok/s，不写完整图通过，不写 43/43，不启动 AgentX。
- 端口开着：`live_contrast_not_executed`。不自动开一轮 AgentX 机群运行。

`.scratch/real-serving-2026-10-28/` 下的证据目录只被引用，本标签器不读取它们，也不补写里面的数值。

## 不关闭、不重做

RS-1、RS-3、RS-9 完成，不关闭 RS-10。一张有限链不是机群完整图。dig、homepage、#91、RS-2、RS-6、embedding/rerank、RS-11、RS-12 不在这张卡里。公式不改。ProtocolError 不放宽。软核心保持 tip 上的约 10963，不超过 11000，核心增量优先为 0。

Eng 在 Researchy CLEAR∥QA Mac 双绿之前保持 HOLD，不 squash；双绿之后再钉 sha。本变更不代替那两次审查，也不合并。

## 复算

```bash
uv run python benchmarks/agentx_fullgraph_replay.py
uv run pytest tests/performance/test_agentx_fullgraph_replay.py tests/core/test_code_size.py -q
uv lock --check
```

报告里的 `clear` 是 `full_graph_and_replay`。`clear_means` 是 `full-graph honesty + continuous replay policy honesty`。`clear_does_not_mean` 是 `short-chain=full-graph or 43/43`。`full_graph.verdict` 是 `unsupported_context`。`replay.verdict` 是 `policy_mismatch`。`full_graph_passed` 为 false。`claim_43_of_43` 为 false。`comparable_continuous_tok_s` 为 false。

## W3-6 不在这页

2026-11-03 的 Formal 重测是另一张卡，写在 `docs/research/agentx-fullgraph-context-live-2026-11-03.md`。这页仍是 RS-10 Soft-OK。它不是那张 Formal 的证明，也不改上面的已发表事实。
