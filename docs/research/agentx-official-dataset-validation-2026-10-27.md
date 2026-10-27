# AgentX 官方下载数据验证

日期：2026-10-27。数据下载到 `/Users/zcw/Downloads/agentx-official-2026-10-27/`，不进入源码仓库。

**历史范围：** 本报告记录修复前 `72fe85dd` 的完整性与计数自一致，不代表官方等价重建。随后发现的差异见[修复前官方核验](agentx-official-reconstruction-parity-2026-10-27.md)；v3 正文、Chat 与等待对齐及优化结果见[修复与验证记录](agentx-1.0.7-alignment-validation-2026-10-27.md)。本页的随机 completion 耗时不作为新 Chat 负载的优化基线。

## 验证基线

本轮开始后，共享工作区由 `e36eab99` 切换为已提交的 `72fe85ddc81c2d2e4e4bbf7dbf37d56b24e5f516`。以下检查均针对切换后的实际源码，并校验运行前后 HEAD、相关源码、原生库、tokenizer 和输入文件未变化。

当前版本的 AgentX 离线准备使用原生确定性块采样器，生成 `completion` 请求；不接受 `text_corpus` 配置。本轮没有沿用切换前工作树的 Chat 快照/本地文本语料方案，也没有用先前测试结果证明新版本。真实模型服务尚未提供，本机已知端点均未运行。

本次只下载和验证，不修改产品源码，不启用整树循环、快照预热等 P1 场景，也不增加 HTML/CSV 报告能力。

## 下载身份与完整性

两份文件均由现有 Hugging Face 客户端从官方仓库下载，固定 revision；大小和 SHA-256 与官方 LFS 元数据一致。

| 数据 | Revision | `traces.jsonl` 大小 | SHA-256 |
| --- | --- | ---: | --- |
| [Full](https://huggingface.co/datasets/semianalysisai/cc-traces-weka-062126/tree/23f152f6f0f9399a85901b89a6458def0ef16729) | `23f152f6f0f9399a85901b89a6458def0ef16729` | 1,847,151,435 bytes | `29b6a19e751ff5230771519aab755f80a0f43a4ba9cf96b72d3a6a437ec99276` |
| [256k](https://huggingface.co/datasets/semianalysisai/cc-traces-weka-062126-256k/tree/8fecd2fc56694469f758f0afbbb6335ad3043740) | `8fecd2fc56694469f758f0afbbb6335ad3043740` | 568,864,747 bytes | `e39cd2ff3eba21d4a3664be51da743ac3d2149a1933898cafc7bfeac8147eeef` |

各自目录同时保留官方 README；下载记录为父目录下 `full-download.json`、`256k-download.json`。Full 与 256k 是不同工作负载，不能混合统计或以一份代替另一份。

## 已通过：全部源记录与依赖图

| 项目 | Full | 256k |
| --- | ---: | ---: |
| 根 trace | 393 | 393 |
| 模型请求 | 98,827 | 68,266 |
| 源 input tokens 合计 | 21,635,381,376 | 6,891,228,864 |
| 源 output tokens 合计 | 106,474,498 | 58,728,807 |
| `out=0` 请求 | 41 | 28 |
| 实际扫描最大源 input | 989,824 | 255,808 |
| 实际扫描最大 `in + max(out, 1)` | 996,579 | 255,999 |
| 最大单根请求数 | 4,114 | 3,551 |
| 最大单根恢复链数 | 737 | 737 |
| 图与源身份/顺序守恒 | 全部通过 | 全部通过 |
| 扫描耗时 | 56.84 秒 | 15.57 秒 |
| 扫描进程峰值 RSS | 1,594,703,872 bytes | 724,500,480 bytes |

请求数、输入及输出总量均精确匹配固定版本官方 README。模型请求分母是主请求加子 agent 内请求，不把子容器再计一次。未按条数、上下文长度或分支过滤；Full 的长请求仅记录，没有按 256k 模型预算删除。

737 是一棵图恢复出的分支 Session 数，不是 HTTP 同时在途数，也不等于官方根树 lane 数。最大根内到达跨度为 917,239.434 秒；原始节奏回放需要单独考虑该时间跨度。

扫描只证明源记录、链恢复和 DAG 合法性，不证明正文生成、HTTP 完整性或真实模型性能。

证据位于仓库的 `.scratch/agentx-official-full-audit-2026-10-27/` 和 `.scratch/agentx-official-256k-audit-2026-10-27/`，各自包含 `scan.json`、`scan-completed.json`、逐根源计数与图摘要。脚本为 `.scratch/agentx_full_validate_2026_10_27.py`。

## 正文与 HTTP 验证状态

256k 正式 `prepare_trace` 全量任务曾启动：使用仓库的 `repository/tokenizer/qwen3-5`，上下文预算 262,144、seed 42、4 个原生 worker、512 MiB hash 缓存、causal 模式和 1 秒根间隔；未设置请求 limit、截短正文或增大上下文门槛。最后一条进度记录为 897.78 秒、已交给准备器 3,800 个源请求，峰值 RSS 2,352,185,344 bytes。此计数是源请求交付进度，不是已封存通过的产物行数。

用户随后明确选择“全量结构＋代表性正文与 HTTP 验证”，因此主动中断该全量任务（exit 130），不是判为产品准备失败或全量通过。未发布完整 prepared 目录，临时发布目录也已清理；原始数据、日志及中断证据保留。

代表性正文与受控 HTTP 已通过：从真实 256k 数据中按固定规则选取原始索引 35、331 的两个完整根树，合计 150 请求、21,040,640 输入 tokens。根内不删除请求、不截断上下文，保留源身份及相对时间；覆盖 252,160-token 长输入、75 轮链、子 agent 和源 out=0。代表性源文件 SHA-256 为 `9082e3cbf01ddcbbcf80dc69b07dd199e294aa0b940af82cd291fd7e6012292d`。完整 256k 源未发现深度大于 1 的子 agent 或 async 标记，因此不宣称真实样本覆盖这两项。

正式产物位于 `/Users/zcw/Downloads/agentx-official-2026-10-27/prepared-representative/`；Parquet 为 150 行、111,270,319 bytes，SHA-256 `0af155323ec64c0683f4633b258a7c96e3a411743c81c8b4ef625f8ff5acb6db`。完成了实际全文 token 长度校验，没有以块数估算代替最终文本计数。

受控 HTTP 使用有限源 `trace-causal` 与 `openai-completions`，并发 4，显式 `time_scale=10000`（源间隔除以 10000），不设置 limit/stop。150 个请求全部发送并成功，正式 Turn/Attempt 各 150 条，offered/admitted/completed attempts 均为 150；源身份、发送预算、正文多重集与封存 Parquet 行数一致，无重试或遗漏。149 种正文＋预算组合中的 1 个重复请求保留。最大请求 JSON 为 1,853,363 bytes，服务端按实际体量设置接收上限，没有截短请求。

受控服务在 Run 前使用同一目标 tokenizer 构造并重编码确认输出长度，再发送 SSE；只声明实际构造出的 completion_tokens，prompt/total usage 保留缺失。原始六请求 smoke 曾因固定预算契约拒绝短输出而报 ProtocolError，该失败报告保留；修正的是 mock 输出构造，没有改动产品期望或伪填源预算。正式代表性 Run 全部通过，但这些是合成输出，不是真实 LLM 生成、原始节奏或模型性能验收。

代表性证据在 `.scratch/agentx-representative-2026-10-27/`：`selection.json`、`prepare-profile.json`、`count-comparison.json`、`diagnostic-report.md` 与 `http-controlled/report.json`。HTTP Run 使用正式 SQLite/Parquet 路径；检查前后 HEAD、源码、原生扩展与脚本一致。

Full 本轮只完成上述全量结构检查，尚未执行全量正文准备或 HTTP Run；256k 全量正文也未验收通过。用户选择的“全量结构＋代表性正文与 HTTP”范围已完成。

## 重建性能与既有优化复用

已复用的能力包括 Qwen/Mooncake/AgentX 共用的 Rust `TraceHashInflator`、worker、块缓存、有界队列和 GIL 释放。当前 150 请求样本的缓存为 318,589 次命中、10,171 次未命中，命中率 96.91%。不能把重建慢归因于没有接入原生生成优化。

一次正式准备的总耗时为 41.60 秒，分段观察如下：

| 调用阶段 | 墙钟耗时 | 占准备入口耗时 |
| --- | ---: | ---: |
| 完整 prompt 重编码验长 | 36.56 秒 | 87.89% |
| native `inflate` 调用 | 1.95 秒 | 4.69% |
| JSON 序列化 | 0.42 秒 | 1.01% |
| Parquet append/close | 0.81 秒 | 1.95% |
| 源读取与图恢复 | 0.034 秒 | 0.083% |

这是各调用边界观察到的墙钟时间，不能将 `inflate` 的 4.69% 当作原生后台 worker 的全部 CPU 占比；后台生成可能与验长重叠。当前关键路径的主要开销是每个长 prompt 单独完整重编码。

对同一份已发布正文做固定次序的完整计数对照，保持每条请求的长度断言：

| 方法 | 编码调用耗时 | 含读取/JSON的整次复核 |
| --- | ---: | ---: |
| 当前逐条 `len(tokenizer.encode(prompt))` | 36.14 秒 | 37.28 秒 |
| 现有 `ModelTokenizer.count_batch()`，每批最多 4 条/1,048,576 源 token IDs | 12.53 秒 | 13.62 秒 |

计数步骤加速 **2.88 倍**，耗时减少 **65.33%**；150 条正文与实际 token 长度的有序摘要完全一致（`ad768e589cca3fe79e6a0dc3947e358991138c6fb20de8fdb7ee3d747233bb5a`），Parquet SHA 也未变化。没有跳过整段校验。对照只执行一次固定顺序，且 batch 复核没有与生产中的原生预生成并行；不能据此宣称完整准备流程已加速 2.88 倍。进程 RSS 高水位约从 1.77 GiB 到 2.03 GiB，是累计高水位观察，不是独立测得的批量净内存增量。

最小改进优先级：

1. **先接入既有有界批计数。** 保留每条全文长度断言、原请求次序、错误和原子发布语义；同时限制批请求数与输入规模。沿用之前 embedding/rerank 的方式和 `count_batch` 接口，但不机械套用其短文本 65,536-ID 阈值，否则大部分 AgentX 长请求仍会单独计数。
2. **重复实验直接复用 prepared 产物。** 当前 `generate` 的自动产物缓存没有覆盖 `prepare-trace`；已有 prepared 包可重复使用，运行时 PreparedCorpus 缓存也已存在。后者不能消除第一次正文生成成本。
3. **暂不优先改 Rust workers/cache 或移除验长。** 本样本的原生缓存已生效；通用原生 decode 替换还涉及模型后处理，之前试验并未作为普遍优化保留。新优化须对接入后的完整准备流程做同条件对照，不能用当前计数微测替代。

本轮完成诊断与复用方案验证，**未修改生产代码、未声称完成性能优化验收**。相关实现与既有证据见 [trace_prepare](../../perf_benchmark/corpus/trace_prepare.py)、[公共 tokenizer](../../perf_benchmark/core/tokenization.py)、[首次文本生成优化记录](../text-generation-performance-2026-10-19.md)、[原生 hash 验证记录](../trace-hash-rust-validation.md)。
