# AgentX 官方重建一致性核验

日期：2026-10-27。本文记录修复前 `72fe85dd` 的结论：**该版本不是 AgentX 官方默认重建的等价实现。** 已比较的链规划与输出预算一致，但合成正文、Chat 角色、实际输入计数以及两个真实 SPAWN 等待行为存在差异。

后续已据此完成 v3 Chat 重建及等待对齐；实现、官方数据复核和同负载优化对照见[修复与验证记录](agentx-1.0.7-alignment-validation-2026-10-27.md)。本文保留修复前证据，不代表修复后状态。

上一轮 [数据验证与性能诊断](agentx-official-dataset-validation-2026-10-27.md) 证明本工具的请求完整性，以及标量/批量计数自一致；没有证明与官方重建一致。本次新增原官方执行对照，不能用上一轮 150/150 成功代替这项验收。

## 固定参照与执行方式

- 本项目：`72fe85ddc81c2d2e4e4bbf7dbf37d56b24e5f516`，未修改产品代码。
- 官方：[AgentX Harness 1.0.7](https://github.com/SemiAnalysisAI/agentx-harness/tree/0f885254c30522e58b601848ca70d5bed1662694)，commit `0f885254c30522e58b601848ca70d5bed1662694`。
- 相同真实样本：原 256k 数据中的两个完整根，150 请求，SHA-256 `9082e3cbf01ddcbbcf80dc69b07dd199e294aa0b940af82cd291fd7e6012292d`；同一 `repository/tokenizer/qwen3-5` 资产、seed=42。
- 两边 tokenizer 相关依赖相同：Transformers 4.57.6、tokenizers 0.22.2、huggingface-hub 0.36.2。官方安装在仓库外的独立 Python 3.12.9 环境，不改变项目依赖。
- 实际执行原官方 `PromptGenerator`、`WekaTraceLoader.convert_to_conversations()`、`UserSession.advance_turn()`、`ChatEndpoint.format_payload()`，没有重新实现这些算法。官方 8 个相关源码文件与固定 Git 提交逐字节相同，官方 checkout 无 tracked modifications。
- 本次原官方参照显式构造 `PromptGenerator`，采用其 Shakespeare/sonnet 语料，SHA-256 `e0e13a826912a4a81bb3a582aa73c4af0675bdeee6ddf6d505efb63d562d496f`，经目标 tokenizer 处理后为 1,145,869 个 token IDs。cache-bust 显式关闭，未拼接 live response。官方 CLI Weka loader 未指定 `datasets[].prompts.corpus` 时由 resolver 默认选择 `coding`；本次离线参照不是该 CLI 默认正文，本工具当前固定 Shakespeare 语料也未证明与 coding 等价。
- 唯一本地加载适配：官方 Hub resolver 在离线模式下不接受本地绝对 tokenizer 路径，改用其原 `_build_with_kwargs()` 包装相同本地 `AutoTokenizer`。随机流、重建和 encode/decode 方法未修改。此适配及实际入口都记录在官方参照 manifest 中。

没有启动模型服务或运行官方正式性能场景；这是一致性核验。

## 对照结论

| 维度 | 覆盖范围 | 结果 |
| --- | --- | --- |
| 链归属、链内顺序与前驱 | 完整 256k，393 根 / 68,266 请求 | 与原官方 planner 一致 |
| `t/api_time`、链内 end-to-start、记录的首子请求偏移 | 同上 | 已比较字段一致；不等于下游实际派发等待一致 |
| 跨链完成前沿 | 同上，46,878 条依赖 | 与原官方推断函数一致 |
| 源请求身份、输出预算 | 代表性 150 请求 | 全部一致；源 out=0 的一条双方都发送预算 1 |
| 依赖端点与事件 | 代表性 150 请求，152 条边 | 一致；两条 SPAWN 的等待值不同，见下文 |
| 同参数 64-token 块 | 同 seed/root/hash、同 tokenizer | 文本字节及 token IDs 不同，从第一个 token 即不同 |
| 消息角色与上下文 | 原官方 150 次格式化结果 | 不同：本项目为 completion prompt，官方为 Chat messages |
| 实际输入计数 | 一个同源短请求的本地模板计数 | 本项目 448；官方 Chat 模板后 458；不是服务端 usage 测量 |
| 完整请求的 token 前缀形态 | 尚无等价证明 | 当前根内 hash 复用与跨根隔离不能替代官方消息/模板/历史的前缀等价性 |

链规划检查使用原官方 `_build_reconstruction_plans`，全量阶段只执行图规划、不重复生成正文。执行侧的 SPAWN 差异另用真实 loader metadata 和原官方分支控制流核实，没有将静态 planner 的偏移字段误作最终派发等待。

## 正文差异：相同长度不是相同重建

当前原生实现从 tokenizer 词表随机采样，以 `SHA256 → ChaCha8` 固定随机流，加入稳定特殊 token 边界，不读取 Shakespeare。官方从 token 化后的语料按自己的 hash/seed 映射取块，并恢复 Chat 上下文。

固定 root=`13b532ee3aaa0a52b05c3bcc472355ab62b4`、hash ID=0、块长=64、seed=42：

| 项目 | 官方 | 本项目 |
| --- | --- | --- |
| 第一个 token ID | 15108 | 248046（`<\|im_end\|>`） |
| 重新编码后长度 | 64 | 64 |
| 文本 SHA-256 | `a96c056b3e317b4ef1edd0ea899082aaa8a05ff8b7847699570a529821a30881` | `658b7d2781976d7c2c88ce9399899cd8664c147a663d900dc4ed66f0bb067b45` |

本项目探针已与现有 prepared 首请求的真实前缀绑定。官方块 decode→encode 后 IDs 保持不变；所以差异不是拿一方原始 IDs 与另一方重编码 IDs 混比造成的。此反例足以否定“逐字节/逐 token 与官方一致”，无需把不同请求格式强行转成同一种字符串再比较。

## Chat 与计数分母差异

原官方把两个根转为 4 个 Conversation、150 个 Turn，使用 `deltas_with_responses`。实际格式化的 150 个请求中，145 条含 assistant 历史，6 条发生 context reset。原 `UserSession.advance_turn()` 的 150 次累计结果与 formatter 输入完全相等，`should_store_response()` 均为 false；assistant 内容来自 trace 重建，不是现场模型回答。

本项目这 150 条全部保存 `{prompt: ...}` 并由 `openai-completions` 执行。source input 数相同不代表消息框架和服务实际 prefill 长度相同。一个源 input=448 的短请求：

- 本项目 completion 正文重新编码：448。
- 官方 user 内容单独重新编码：448。
- 官方 messages 使用同一目标 tokenizer 本地模板、`add_generation_prompt=true`：458。

458 是本地模板实算值，不是服务端实测 usage。未重新计数全部 150 条 Chat 输入，不外推所有请求的模板增量。

当前样本的源输入均为 64 的整数倍，不能用这轮证据宣称 partial tail、缺失 hash 等所有边界均已对齐。

## SPAWN 派发时间也存在差异

两个真实源路径的依赖端点/事件相同，但本项目与官方默认非重叠分支路径使用不同等待基准：

| 根 / 零基源路径 | 本项目计划等待（原始节奏 `time_scale=1`） | 官方默认 |
| --- | --- | --- |
| `13b532…`：`[1] → [2,0]` | 父请求实际完成后再等 0.951 秒 | 父请求完成后立即派发 |
| `d44966…`：`[39] → [40]` | 父请求实际完成后再等 181.976 秒 | 父请求完成后立即派发 |

本项目按 child first time 减去 parent recorded end 恢复间隔；官方这条非重叠 post-completion 路径按 child first 减 recorded branch start 计算子链内部偏移，这两例均为零。表中秒数是源时间间隔及 `time_scale=1` 的计划等待，不是上一轮 `time_scale=10000` 受控 HTTP 的实测休眠时长。

除原 `_child_dispatch_offset_ms` 计算外，还用真实 150 请求 loader metadata 与原官方测试 harness 执行了 `BranchOrchestrator.on_credit_issued → intercept`：两例在 issue 后均未提前派发，在 parent completion 后立即各派发一次，未注册 sleep offset，`children_delayed=0`。不是仅凭方法名或 `post` 标签推断。

这证明默认执行行为不同；它本身不判定哪种源时间解释更适合本项目。但若验收目标是复现官方默认行为，当前不能通过该项一致性验收。没有将完整官方 orchestrator 或真实模型服务的端到端性能记为已验收。

## 对后续工作的影响

当前产物可表述为“基于 AgentX trace 的本工具自定义回放”，不能标成“官方 AgentX 等价重建”。已有请求完整性、确定性和批量计数收益仍然成立，但与官方一致性是另一项检查。

若目标是官方等价，需先对齐正文语料与随机映射、Chat/history/reset/模板语义，并明确上述 SPAWN 等待规则，再对同一输入逐项比较。之后再验证批量计数等优化的完整流程收益；可以继续复用 tokenizer、缓存、并发和存储基础设施，不能把 Qwen 的正文采样策略直接等同于 AgentX 官方策略。

本次仅核验与记录，**没有修改生成器、调度器或其他生产代码**。这些是本次一致性核验发现的具体差异，不混入原 13 项路线的历史遗留。

## 证据

本地机器证据位于 `.scratch/agentx-official-comparison-2026-10-27/`：

- `official-reference/official-manifest.json`：官方版本、环境、输入及语料。
- `official-reference/source-provenance.json`：原源码及 UserSession 累计行为核验。
- `official-reference/official-chat-payloads.jsonl`：原 formatter 的完整实际请求内容。
- `native-official-comparison.json`：块、身份、预算、角色与短请求计数对照。
- `full-chain-comparison.json`、`replay-and-frontier-comparison.json`：全量规划与代表性执行依赖对照。
- `official-spawn-control.json`：两个真实等待反例的原官方控制流结果。

官方源码：[语料/上下文重建](https://github.com/SemiAnalysisAI/agentx-harness/blob/0f885254c30522e58b601848ca70d5bed1662694/src/aiperf/dataset/loader/weka_synth_buf.py)、[loader](https://github.com/SemiAnalysisAI/agentx-harness/blob/0f885254c30522e58b601848ca70d5bed1662694/src/aiperf/dataset/loader/weka_trace.py)、[分支执行](https://github.com/SemiAnalysisAI/agentx-harness/blob/0f885254c30522e58b601848ca70d5bed1662694/src/aiperf/timing/branch_orchestrator.py)。本项目：[离线准备](../../perf_benchmark/corpus/trace_prepare.py)、[源时间与图](../../perf_benchmark/corpus/trace_sources.py)、[原生块生成](../../perf_benchmark/corpus/rust/src/lib.rs)。
