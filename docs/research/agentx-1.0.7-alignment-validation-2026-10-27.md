# AgentX 1.0.7 正文、Chat 与等待对齐验证

日期：2026-10-27。本轮基于 `72fe85ddc81c2d2e4e4bbf7dbf37d56b24e5f516` 的工作区实现，未提交。
范围仅为正文重建、Chat 上下文、分支等待及其离线准备优化；未扩展 P1、HTML、CSV。

## 本轮变更

- AgentX 独立使用官方 1.0.7 的语料块映射与 Chat 重建规则，不再调用 Qwen/Mooncake 的词表随机采样器。
  `text_corpus` 必须为显式本地 UTF-8 文件，准备过程不联网下载；语料 SHA-256 写入 manifest。
- 按官方规则恢复 system/user/assistant、delta/reset、上下文压缩、assistant block cap 与 partial/missing-hash
  尾部命名。每个 Turn 保存完整 Chat 快照，复用现有 `openai-chat` snapshot 发送，不拼接现场回答。
- SPAWN 有正的父持续时间且与父重叠时锚定父开始；其他情况锚定父完成，使用 `child_first − recorded_spawn`
  作为额外等待。缺失/零宽持续时间使用完成依赖。未修改公共调度时钟、指标公式或 P1 执行方式。
- 完整 Chat 模板计数复用 `ModelTokenizer.count_chat_batch`，每批最多 4 条、源输入累计预算 1,048,576 tokens。
  单条超预算请求独占一批；此工作量预算不是严格字节上限。正文重建按根/链消费，hash→语料 offset 缓存
  固定最多 8,192 项，不缓存所有请求的正文快照。

AgentX prepared 版本为 **v3**，旧 v2 直接拒绝并重新准备；其他来源格式仍为 v2。
`metadata.source_input_tokens` 保留源 `in`，`input_tokens` 保存完整本地 Chat 模板计数，方法显式标记
`local_chat_template`。上下文容量按后者加发送输出预算检查，服务返回的 usage 独立保存。
源 `out=0` 仍保留为 0，发送预算仍为 1。旧 AgentX Rust 专用 `workers / queue_capacity / cache_max_bytes`
配置直接拒绝，没有无效配置、旧随机正文回退或格式迁移。

入口与契约见 [准备示例](../../examples/agentx-prepare.yaml)、[有限源回放示例](../../examples/trace-causal.yaml)
和[生产 Trace 说明](../production-traces.md)。已有整树示例仅更新输入格式/Chat Executor 配对，没有增加 P1 能力。

## 固定官方参照

- AgentX Harness 1.0.7：`0f885254c30522e58b601848ca70d5bed1662694`。
- 256k 数据 revision：`8fecd2fc56694469f758f0afbbb6335ad3043740`。
- 代表性输入为两个完整根、150 请求，SHA-256：
  `9082e3cbf01ddcbbcf80dc69b07dd199e294aa0b940af82cd291fd7e6012292d`。
- 相同 `repository/tokenizer/qwen3-5` 资产、seed=42；原官方 `PromptGenerator` 的 Shakespeare/sonnet 参照 SHA-256：
  `e0e13a826912a4a81bb3a582aa73c4af0675bdeee6ddf6d505efb63d562d496f`。
- 参照来自固定版本的原 `PromptGenerator / WekaTraceLoader / UserSession / ChatEndpoint`，独立环境与
  本项目使用相同 tokenizer 依赖。为隔离本轮比较，cache-bust 关闭、未拼接 live response。
  唯一本地加载适配及源码指纹见[修复前官方核验](agentx-official-reconstruction-parity-2026-10-27.md)。

正文一致性及 150/150 结果只证明上述显式 sonnet/`PromptGenerator` 参照范围。固定版本的官方 CLI
Weka loader 在未指定 `datasets[].prompts.corpus` 时由 resolver 默认选择 `coding`；该默认正文与本工具
当前固定 Shakespeare 语料不同。本报告没有证明官方 CLI 默认 coding 正文等价。2026-10-28 的真实服务
对照另将官方 `prompts.corpus` 显式设为 `sonnet`，并逐条核验实际发送正文。

## 一致性结果

| 检查 | 范围 | 结果 |
| --- | --- | --- |
| 完整 Chat messages、reset、官方会话命名 | 2 个完整根、150 请求 | 150/150 相等，源身份集合相等 |
| 源链与时间/前驱字段 | 256k 全 393 根、68,266 请求 | 原官方对照一致；接口调整前后所有图字段相同 |
| 跨链完成前沿 | 同上，46,878 条 | 原官方函数对照一致 |
| 正文尾部命名所需 fork 字段 | 2,090 scopes、9,602 条存活链 | 原官方 preamble/detect 函数逐项一致 |
| 完整会话命名与初始 tool/system 字段 | 全量 9,602 条链，含 aux/fa/wg；另补非零 prefix 小样本 | 原官方 planner 对照一致；真实发布里的这两项初始 token 字段均为零 |
| 执行依赖端点、事件与等待 | 代表性 150 请求、152 条边 | 无差异；此前两个 SPAWN 等待反例已消除 |
| prepared 消息、正文、模板 token 语义、输出预算 | 150 请求 × 6 次完整准备 | 全部通过；六份正式行字段、正文及 Parquet SHA-256 相同 |

旧报告中的 0.951 秒、181.976 秒是 `time_scale=1` 的计划等待，现已对齐为父完成后立即派发；
不把这些数当作加速 HTTP 回放的实测睡眠时间。完整 393 根只做图与字段比较，没有生成全部正文，
也没有把全部 SPAWN/JOIN 的运行期行为标成已逐项验收。

小规模回归使用原官方生成的 9 个便携 oracle、21 个 Turn，覆盖共享块、partial/missing-hash 尾部、
system 前缀、压缩、重复请求/reset、assistant cap、零输出等。另覆盖重复根拒绝、缓存逐出后确定性、
历史快照不受后续修改、批量计数边界、模板容量检查和 v2 拒绝。

## 同负载优化对照

正式脚本：[agentx_reconstruction_parity.py](../../benchmarks/agentx_reconstruction_parity.py)。
比较同一份已经对齐的 Chat 生成算法：基线将 `count_chat_batch` 临时替换为逐条 `encode_chat`；
优化组使用原公共批量接口。正文、输入、tokenizer、seed、批边界、Parquet/manifest 发布流程相同，
不与修复前的随机 completion 负载混比。

预先固定三轮交错顺序：scalar→batch、batch→scalar、scalar→batch，六个新进程；保存每次准备总时长、
计数时长、进程峰值 RSS、所有正式行字段与正文摘要。官方模板 token IDs/计数先独立生成一次，后续
相同 messages 与固定 tokenizer 资产可复用该结果，避免把额外验收重编码计入准备时长。

固定序列全部完成，未追加轮次：

| 执行顺序 | 模式 | 完整准备（秒） | 其中计数（秒） | 进程峰值 RSS（MiB） |
| --- | --- | ---: | ---: | ---: |
| 1 | scalar | 23.396 | 20.485 | 897.1 |
| 2 | batch | 12.064 | 8.896 | 1714.8 |
| 3 | batch | 11.906 | 8.813 | 1510.6 |
| 4 | scalar | 23.385 | 20.495 | 1099.3 |
| 5 | scalar | 23.305 | 20.389 | 1240.8 |
| 6 | batch | 12.691 | 9.299 | 1458.0 |

完整准备中位数 **23.385 → 12.064 秒，1.94×**；其中计数 **20.485 → 8.896 秒，2.30×**。
进程峰值 RSS 中位数 **1.074 → 1.475 GiB，增加 411.3 MiB（37.4%）**。RSS 记录在准备结束、
额外结果复核前，包含该新进程的启动与参照 catalog；它不是只计 tokenizer 的内存。批量计数至多 4 条
也不是总内存上限：还包括 RowsWriter 的 128 行序列化缓存、语料 token 表和单根图。

这是一台开发机上的同负载对照，运行时 1 分钟 load 约 2.25–3.29，存在其他用户任务的可能，
未停止无关进程。它不是固定空闲目标压测机的正式性能验收；全部轮次和内存代价一起保留，
不由最好一轮推导普遍收益。计时后仅做无行为变化的 lambda→def、未使用 import 清理和许可打包配置；
原基准保存当时源码/脚本指纹，未为这些整理重跑性能。

## 代表性 Chat HTTP 闭环

使用最后一份 batch v3 产物、`trace-causal`、`time_scale=10000`、HTTP 并发 4，cache isolation 关闭。
全部 150 请求、4 Sessions 完成；正式 SQLite 与封存 Parquet 各保存 150 Turns、150 Attempts。
offered/admitted/completed 的 Attempt 计数均为 150，Session 计数均为 4，没有缺失、重复身份、重试或失败。149 个独特消息/预算组合及
1 次真实重复全部保留，服务端收到的 messages+budget multiset 与准备包完全相等，12 项检查均通过。

受控服务预先构造 139 种输出预算的合成文本并用同一 tokenizer 实际重计数；发送 Chat SSE
`delta.content`，completion usage 来自该计数，prompt/total usage 不可观测时省略。
这证明完整请求和事实保存流程，不代表真实 LLM 生成、原速回放或服务器性能。

## 测试与未验收边界

准备→Chat HTTP→结果保存及 reader 集成：28 passed；分支与链相关检查：75 passed。
完整回归在性能序列结束后执行。首次调用发现 7 个既有整树测试仍构造旧 v2 completion 样本，
在 403 passed/33 skipped 后主动中断，完整日志保留；将它们更新为 v3 Chat 后重新执行完整回归，
保留原行为断言，不以放宽版本检查或恢复旧路径解决。最终验证结果：

- `uv lock --check` 通过。
- `uv run pytest --cov --cov-config=tests/executor/coverage.ini`：**2,914 passed、50 skipped、2 deselected**，
  578.71 秒，无 warning；Python 执行链语句与分支综合覆盖率 **95.40%**，满足 90% 门槛。
- 显式启用本机已下载官方样本，`tests/corpus/test_official_trace_sources.py`：**33 passed**，12.69 秒，
  无 warning，包含 AgentX v3 与 Qwen/Mooncake 等现有路径。该命令的样本开关与完整回归不同，数量不简单相加。
- 变更文件 Ruff 检查、`git diff --check` 通过。wheel 构建通过，已检查其中包含新重建模块及第三方 LICENSE/NOTICE。
- 未启用 C1000 实时校准或真实模型 E2E；跳过项不作为验收通过。未修改 Rust，不涉及原生生命周期改造。

完整日志：`.scratch/agentx-alignment-full-pytest.log`；首次中断日志：
`.scratch/agentx-alignment-full-pytest-attempt-1.log`；额外官方样本日志：
`.scratch/agentx-alignment-external-traces.log`。测试完成后未再改生产逻辑。

- 未执行完整 full/256k 的全部正文重建；用户选定范围为全量结构＋代表性正文/HTTP。
- 未运行真实模型服务或完整官方 benchmark；不声称官方成绩、P1 稳态方法或服务端缓存效果等价。
- 原官方 schema 不支持深度 ≥2 的嵌套，完整发布也没有该形态。本工具既有深层图支持不等于
  官方命名/正文等价；不同祖先复用同一个 agent_id 时，深层 partial-tail namespace 仍可能复用。
- 过短自定义语料会明确拒绝；官方在部分尾部路径会直接截短。这一差异不隐藏，也不声称该输入边界等价。
  固定官方 Shakespeare 与此次公开数据检查未触发此限制。
- 来源版权与原实现归属见[第三方声明](../../third_party/agentx-harness/NOTICE.md)。

## 本机证据

`.scratch/agentx-official-comparison-2026-10-27/` 中保存：

- `implementation-parity.json`：150 个 messages/reset/namespace 比较。
- `replay-and-frontier-comparison-aligned.json`：152 条执行依赖与全量完成前沿。
- `full-fork-details-comparison.json`、`chain-details-graph-invariance.json`：全量链细节与接口前后不变性。
- `full-namespace-prefix-comparison.json`：全量会话命名与初始 prefix 字段。
- `official-reference/`：原官方源码、输入、语料、环境指纹与实际请求。

`.scratch/agentx-aligned-benchmark-2026-10-27/` 保存固定计划、官方参照 catalog、六轮结果和汇总；
`.scratch/agentx-aligned-chat-http-2026-10-27/` 保存 HTTP 报告、SQLite、同源 Parquet 与响应计数证明。
六份 Parquet SHA-256 均为 `b9273dfd1a87eae05f18236295d06d754e3f8f93cc566b64335375ae0ab93b3d`。

修复前数据完整性、耗时与计数诊断保留在[历史下载验证](agentx-official-dataset-validation-2026-10-27.md)，
修复前差异保留在[历史一致性核验](agentx-official-reconstruction-parity-2026-10-27.md)。历史结果不覆盖本轮验收。
