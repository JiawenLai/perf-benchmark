# 生产 Trace：先准备，再回放

`perf-benchmark dataset prepare-trace` 在 Run 外读取本地官方文件，合成请求正文，校验长度，原子发布
`data.parquet`、`manifest.yaml` 和可编辑的 `input.yaml`。Run 的 Loader 只读发布后的 Parquet；
六个来源各有自己的 Normalization Plugin。Selector 负责 timeline/causal 选择，Scheduler 负责到达时间和依赖。
这避免在测量前的 Run 准备阶段对每个请求生成随机 token。

## 获取和固定原始数据

将数据下载到仓库外。保存来源提交或 release、完整文件 SHA-256 和 tokenizer 版本；准备命令也把
输入文件的实际绝对路径及 SHA-256、tokenizer fingerprint、行数和本项目生成器算法写入 manifest。
除 ServeGen 自有来源配置外，`source_revision` 必填，作为 `upstream.declared_revision` 保存；
它是调用者声明的版本，不表示准备命令已经向上游核实该 revision。可选的 `source_uri` 应指向实际
下载来源，写入 `upstream.uri`；省略时记录当前本地输入文件的 `file:` URI，不猜测仓库或固定数据集。
文件 SHA-256 标识实际读取的内容，不能由 URI 或声明版本替代。本次核验的官方
代表性样本及字段清单在本机未跟踪目录
`/Users/zcw/Downloads/perf-benchmark-official-trace-samples-2026-09-21/manifest.json`；这些样本
不是项目内的人造 fixture。完整数据由使用者按以下位置下载：

| 来源 | 官方位置 | 准备输入 | 时间单位 / 缓存边界 |
| --- | --- | --- | --- |
| AgentX | [官方发布目录](https://inferencex.semianalysis.com/datasets) 中的 `cc-traces-weka-062126`（full）与 `cc-traces-weka-062126-256k`；已知 [256K 固定版本](https://huggingface.co/datasets/semianalysisai/cc-traces-weka-062126-256k/tree/8fecd2fc56694469f758f0afbbb6335ad3043740) 提供 `traces.jsonl` | JSONL 或 Parquet WEKA 记录 | 会话内相对秒；64-token hash，根会话隔离；根到达间隔由 `root_interval_s` 合成 |
| Qwen-Bailian | [官方仓库](https://github.com/alibaba-edu/qwen-bailian-usagetraces-anon/tree/5f7439c51ec248a0c585f7d90a41a6f57773b912) 四个 Git LFS JSONL：`qwen_traceA_blksz_16`、`qwen_traceB_blksz_16`、`qwen_thinking_blksz_16`、`qwen_coder_blksz_16` | 实际 LFS 内容，不是 pointer 文件 | 相对秒；16-token hash |
| Mooncake | [FAST’25 traces](https://github.com/kvcache-ai/Mooncake/tree/7faef38bc5e62460d7a6ece2711864c45c18043c/FAST25-release/traces) 的 conversation、toolagent、synthetic JSONL | JSONL | 相对毫秒；512-token hash |
| BurstGPT | [仓库旧版](https://github.com/HPMLL/BurstGPT/tree/d895a53bb7b8ec137d0d2fe203b335835a78c10a/data) 或 [v2.0 release](https://github.com/HPMLL/BurstGPT/releases/tag/v2.0) 的 `BurstGPT_without_fails_3.csv` | CSV | 相对秒；旧版没有 Session ID，新版有 |
| Azure 2024 | [官方一周版下载说明](https://github.com/Azure/AzurePublicDataset/blob/207bed67dd10090b28ad4f745b2cfd41a11aace4/AzureLLMInferenceDataset2024.md) 的 Code/Conversation release | `AzureLLMInferenceTrace_code_1week.csv` 或 `AzureLLMInferenceTrace_conv_1week.csv` | UTC；不要用仓库较早的同名示例 CSV |
| ServeGen | [固定提交](https://github.com/alibaba/ServeGen/tree/d70c8b2d5bc45f4b60a146fbc43dc5523f871c8b) 的 `data/language`、`data/reason`、`data/multimodal/mm-image`、`data/conversations/conversations_hashed.json` | 参数目录或 hashed conversations JSON | `chunk-*-trace.csv` 是生成参数，`chunk-*-dataset.json` 是分布，均不是逐请求记录 |

例如完整 Qwen 文件需用 `git lfs pull`；AgentX 可从固定 revision 下载 `traces.jsonl`；Azure
使用 release assets。下载后在本地运行 `shasum -a 256 <文件>`。不要把匿名 hash 当真实 token IDs。

## 准备与运行

Qwen 示例配置：

```yaml
source: qwen-bailian
input: /local/qwen_traceA_blksz_16.jsonl
source_uri: https://github.com/alibaba-edu/qwen-bailian-usagetraces-anon/tree/5f7439c51ec248a0c585f7d90a41a6f57773b912
source_revision: 5f7439c51ec248a0c585f7d90a41a6f57773b912
model:
  path: /local/Qwen2.5-tokenizer
  context_tokens: 32768
seed: 7
workers: 8
queue_capacity: 32
cache_max_bytes: 4294967296  # 共享 hash 缓存上限，默认 4 GiB
```

```bash
uv run perf-benchmark dataset prepare-trace /local/qwen-prepare.yaml --output /local/qwen-prepared
```

准备包的 `input.yaml` 给出 Loader、Normalization、Selector、Scheduler 的起点，其中
`data_files` 已指向本次发布的 Parquet 绝对路径。补 Executor、SQLite Saver 和目标服务设置；
完整 Run 示例见 `examples/trace-timeline.yaml`。启动服务就绪后运行
`uv run perf-benchmark run /local/run.yaml`。发送的输出 token 预算固定，输入长度加发送预算超过
目标上下文时立即失败，不截断。来源 token 数、发送预算与受测服务返回的 usage 分别保存。

AgentX 准备包的 `artifact_version` 和 manifest `version` 为 **3**，只保存完整 Chat 快照；
旧 AgentX v2 随机 completion 产物必须重新准备，读取时直接拒绝。其他来源的格式仍为 **2**。Parquet 使用
`source_output_tokens` 保存原始来源输出数，使用 `requested_output_tokens` 保存发送预算。
AgentX 的来源 `out == 0` 请求不会被丢弃：参照固定官方 release 的
[`_cap_output`](https://github.com/SemiAnalysisAI/agentx-harness/blob/0f885254c30522e58b601848ca70d5bed1662694/src/aiperf/dataset/loader/weka_trace.py#L1029-L1041)，
来源数保留 0，发送预算设为 1，调整行的 metadata 记录
`adjustment_reason: agentx_min_output_tokens`；manifest 的
`output_token_adjustments.agentx_min_output_tokens` 汇总调整行数，无调整时字典为空。
归一化的 reference 保持来源 0，来源标识为 `dataset_count`，requested 使用预算 1；
响应实际 usage 原样保留，不由这两个值补成 1。源记录没有独立请求终态时，不由零输出推断
失败或取消。读取准备包时校验当前版本，版本不符直接拒绝。

Qwen / Mooncake 的 hash 文本块在 corpus 的 Rust `_native.TraceHashInflator` 中生成，
分别使用 16、512 token 块。解码后再编码的采样方法源自
[trace-replayer](https://github.com/blitz-serving/trace-replayer/tree/84c9193ac67ebbf0e08db161bc9b048d597c2f80)
的 Apache-2.0 实现；当前生成器使用本项目的 `scoped_seeded_v1` 契约，算法名为
`sha256-chacha8-v1`。`seed` 为 `[0, 2**64)` 内的整数，默认 0，实际传入 Rust。

每个块由 `seed`、`hash_scope`、`hash_id` 和 `block_tokens` 共同确定随机流。Qwen / Mooncake 使用
数据集作用域。固定 tokenizer、算法和这些输入时，同一个 hash 块的内容不受 worker 数、队列容量、
缓存命中或访问顺序影响。完整块与不同长度尾块分别缓存，不相互覆盖，也不因同一 hash 同时用于完整块和
尾块而报长度冲突。相同完整块保留精确的共享 token 前缀；不同长度尾块独立生成，不承诺彼此是
逐 token 前缀。这不承诺与官方工具在相同 seed 下生成逐字节相同的文本。

生成器读取实际 `tokenizer.json`，选择并验证可稳定往返编码的单 token 特殊边界，使用
`tokenizers` 0.22.2 解码和重编码采样，每个块均校验目标长度；拼接后还用目标 tokenizer 对
**整条 prompt 再次验长**。没有稳定边界的 tokenizer 会明确失败，不替换 tokenizer 或静默改变
长度。目前验证范围是实际 Qwen2.5 tokenizer 与本地训练的非 Qwen ByteLevel BPE tokenizer；
这不代表任意 tokenizer 或真实模型服务均已验收。

`workers` 是 Rust 生产线程数，采样和拼接释放 Python GIL；带身份的任务和结果队列由
`queue_capacity` 限制，默认容量对应约 1M 个来源 token 的块数。hash 缓存按 Rust 分配容量计数，
默认最多 4 GiB，超限时准备失败且不发布目录，可用 `cache_max_bytes` 调整。manifest 保存
`hash_block_sampling: scoped_seeded_v1`、算法与四项 key、tokenizer strategy/version、缓存上限及
`hits`、`misses`、`partial_blocks`、`peak_cache_bytes`。保留发布包和 manifest 便于核对实际负载；
重新准备时也必须固定来源文件、tokenizer 和算法版本。

当前确定性与 token 长度检查、以及 **2026-09-21 旧随机生成器**的 Python/Rust 性能数据见
[Rust hash 正文生成验证记录](trace-hash-rust-validation.md)。历史吞吐和 RSS 不构成当前确定性
生成器的性能验收；大量长上下文的完整准备耗时与峰值内存仍需按当前实现重新测量。

### 文本块生成的来源边界

| 来源 | 是否使用 hash 文本块生成 | 原因 |
| --- | --- | --- |
| Qwen-Bailian | 是，16-token 块 | 同一 trace 中的 hash ID 保留请求间的前缀复用。 |
| Mooncake FAST'25 | 是，512-token 块 | 官方 trace/replayer 使用 512-token 块；不能沿用 16-token 切块。 |
| AgentX | 官方语料重建，64-token 块 | 对齐 AgentX 1.0.7 的根作用域 hash→语料窗口映射与 Chat 历史；不用 Qwen/Mooncake 的词表随机采样器。原始 Claude 内容不可恢复，官方方法本身也是合成正文。 |
| BurstGPT、Azure 2024 | 否 | 只有请求长度、时间及部分会话字段，没有可恢复前缀复用的块 hash；仅按长度合成正文。 |
| ServeGen language/reason/mm-image | 否 | 官方生成器输出统计合成的请求参数；mm-image 的模态 token 数还需另行生成可发送图片。 |
| ServeGen hashed conversations | 否 | `input_tokens` 的元素数与 `input_token_count` 不对应固定块大小，官方未提供可照搬的块边界；只保留会话/依赖结构。 |

ServeGen 另有 `data/offline/trace_a`–`trace_c`，官方说明包含全局 16-token hash，
但它们属于**整批提交**的离线作业，没有逐请求到达时间，且 content-hash 文件没有输出长度。
它们可复用块采样器，但不能直接当作当前在线 trace 回放输入。

### AgentX 正文与 Chat 快照

准备入口见 [`examples/agentx-prepare.yaml`](../examples/agentx-prepare.yaml)。`text_corpus` 必须显式
指向本地 UTF-8 语料。与官方默认重建比较时，使用固定 AgentX 1.0.7 的
[`shakespeare.txt`](https://github.com/SemiAnalysisAI/agentx-harness/blob/0f885254c30522e58b601848ca70d5bed1662694/src/aiperf/dataset/generator/assets/shakespeare.txt)，
固定同一个 tokenizer 与 seed；准备过程中不联网下载。语料作为第二个 input 保存路径与 SHA-256。

正文按原官方语料块映射、partial/missing-hash 尾部规则及链内 delta/reset 恢复，输出每次请求的
完整 `messages` 快照。assistant 历史来自 trace 合成，不拼接本轮服务返回的回答。Run 使用现有
`openai-chat` Executor 和 snapshot 路径；`trace-causal` 完整有限源示例见
[`examples/trace-causal.yaml`](../examples/trace-causal.yaml)。

`metadata.source_input_tokens` 保留 trace 的原始 `in`；Parquet `input_tokens` 是目标 tokenizer
对完整 Chat 模板的本地计数，`metadata.input_token_count_method=local_chat_template`。该计数包含
角色、历史及 generation prompt，不是服务端 usage；上下文检查使用本地完整计数加发送输出预算。
源长度不能覆盖模板计数，超过容量则失败，不截断或删请求。

完整快照复用公共 `ModelTokenizer.count_chat_batch`。每批最多 4 条请求、累计源输入预算
1,048,576 tokens；超过预算的单条请求独占一批，预算不是严格字节内存上限。
生成顺序、正文和计数语义不随分批改变。原 Rust 专用的 `workers`、`queue_capacity`、
`cache_max_bytes` 不适用于 AgentX，配置时直接拒绝。

### AgentX 的链、时间与数据覆盖

有限源覆盖使用 `trace-causal`；持续稳态负载使用
[`agentx-replay` 示例](../examples/agentx-replay.yaml)。后者的 `max_active_graphs` 表示同时活跃的
整树数，`max_concurrency` 表示 HTTP 并发。每棵树全部结束后抽样补位，每次重放都有独立
执行身份。Executor 的 `cache_isolation` 可选 `none`、`salt` 或 `first_turn_prefix`；示例默认
`first_turn_prefix`，也可按后端支持选择 `salt`。同一树的全部分支及 t* warmup/profiling
共享所选作用域，新的重放和 Trial 更换。marker 在每次完整请求的首条有效 user 内容或
completions prompt 前幂等注入，会增加实际输入文本；salt 通过后端字段隔离。
两种模式均未完成真实后端缓存验证，客户端发送成功不代表缓存隔离已生效。

成对设置 `trajectory_start_min_ratio` / `trajectory_start_max_ratio` 启用 t* 快照，
范围为 0–1。初始活跃链先执行 primer，再执行每 lane 的额外预热配额
（`cache_warmup_requests_per_lane` 默认 10）；`warmup_timeout_s` 默认 1800 秒。
额外预热请求发送一个输出 token，源 reference 长度保持原值。全局预热完成后沿用当前
执行状态进入 `duration_s` 指定的正式阶段。省略两个比例字段时，从完整树开头直接运行，
不执行这套快照预热，也不接受孤立的预热设置。

正式对照读取 `agentx_profiling` 窗口：`agentx_request_itl` 为首末输出事件间隔除以
实际 completion tokens 减一；输出吞吐为 profiling 成功请求的完整 usage 总和除以
包含 drain 的观测时长。缺失 usage 保持 unavailable；预热事实保留，但不进入该窗口。
通用统计仍包括所执行的全部请求。场景锁、context overflow、协议输出资格及缓存有效性
尚未全部验证，因此这些派生结果不能充当官方成绩认证。
当前实现、行为测试及未验收范围见[能力补齐与验证记录](research/agentx-implementation-validation-2026-10-27.md)。

AgentX causal 准备配置另加 `mode: causal` 与 `root_interval_s: 1.0`，运行选择
`trace-causal` Selector/Scheduler，并配置 `max_active_sessions`、`max_concurrency`。
嵌套子代理与会话内相对时间来自 WEKA；`n` / `s` 是要执行的模型请求，`subagent` marker 组织子树，
本身不增加 HTTP 请求。当前实现把同一捕获代理中的请求划分为上下文链，重建链内完成依赖、
跨链的区间完成关系以及子代理 SPAWN/JOIN，而非把全部同层请求强制串成一条链。依赖边标记为
`reconstructed_weka`，原始模型请求通过稳定根身份和 `source_request_path` 保留来源位置。

`api_time` 的有效非负有限值保存为 `source_api_time_s`，并派生 `source_request_end_s`；
缺失或非法值分别以 `source_api_time_availability` 标识，源结束时间保持未知。构图采用明确的
`missing_or_invalid_duration_is_zero_width` 策略，即这类请求的推断区间宽度为零，不把它记为
实测零延迟。`think_time` 及其 availability 也单独保留；依赖的等待时间由源开始/结束区间重建。
同时开始的请求不凭时间强行排序，相接的区间可形成完成依赖。能够确定的启动锚点保存为
`source_spawn_node_id` / `source_spawn_s`；缺少锚点的请求仍保留其来源时间下限。

SPAWN 等待对齐 AgentX 1.0.7：仅当父请求有正的有效 `api_time` 且 spawn 严格早于父结束时，
从父实际开始等待 `child_first − parent_start`；其他情况等待父完成，再等待
`child_first − recorded_spawn`。缺失或零宽父区间走完成依赖。这里保存源时间差，运行时再由
`time_scale` 缩放；不能把它当作受控加速回放的实测休眠时间。

子代理结束时间优先取 marker 的 `duration_ms`，否则由同步作用域推断：包括自身请求区间、同步子任务
的有效结束时间和直接子任务的已知启动时刻，不纳入异步后代的完成时间，分别记录
`source_subagent_end_source: recorded_duration` 或 `inferred_request_intervals`。JOIN 只在存在
对应父请求和可解释的完成约束时建立；异步启动不会凭空变成同步等待。源时间、推断时间与回放时
实际测量时间是不同事实。尚未被本层父请求 JOIN 的同步后代末端继续向上传递；没有模型请求的
中间子任务向上传递启动入口，由最近可用祖先建立启动依赖。设计取舍见
[AgentX 集成影响评估](research/agentx-integration-impact-2026-10-26.md)。

2026-10-27 对既有 **20-root、29,611,306 字节的 256k 样本**做了独立审计：源数据含 1,430 个
`s` 和 1,625 个 `n` 模型请求，合计 **3,055**，另有 65 个 subagent marker。准备解析输出 3,055 条，
逐根请求数守恒，源路径集合、每条输入输出长度及 hash ID 序列均一致；身份唯一且 `validate_graph`
通过。固定版本 JSONL 的首 root 片段也通过，含 129 个模型请求和 4 个 marker。20-root 样本中
有三条来源输出数为 0，解析审计保留了这些真实零值；它们使用上文独立记录的最小发送预算。
专门的 HTTP→SQLite 用例已验证来源 0、reference 0、请求预算 1 与响应 usage 独立保存。
这次样本审计没有生成正文，不能当作整个样本的完整准备或真实模型执行验收。
本机仓外证据在上述样本目录的 `agentx-full-coverage-2026-10-27/`，包含源文件 SHA-256、逐根结果
及 parser 文件指纹。20-root 样本的历史 manifest 声明 revision 为
`8fecd2fc56694469f758f0afbbb6335ad3043740`，其 rows API URL 未绑定 revision；本轮只确认本地文件
SHA-256 与该 manifest 一致，没有重新核实服务器端版本。

随后已下载两份完整发布并完成源图检查：full 为 393 根/98,827 请求，256k 为 393 根/68,266 请求。
另选 2 个完整根、150 请求做代表性正文与受控 HTTP 验证。下载、校验和及历史验证边界见
[完整数据验证记录](research/agentx-official-dataset-validation-2026-10-27.md)；旧随机 completion
实现与原官方的差异见[修复前一致性核验](research/agentx-official-reconstruction-parity-2026-10-27.md)。
v3 的正文一致性、完整准备性能对照及 Chat HTTP 闭环见
[1.0.7 对齐验证](research/agentx-1.0.7-alignment-validation-2026-10-27.md)。完整正文及真实模型性能
没有据此记为通过。

Causal 行携带 sticky 身份，对齐 AIPerf #1567（`d1f80b6f04`）与 agentx-harness #52：

- `correlation_id` 是重建链自己的调度 Session 身份。主链没有父级。
- `parent_correlation_id` 是对应父链的 `correlation_id`，不能单独用来区分 SPAWN 与 FORK。
- 子代理的 `branch_mode` 是 `spawn`。SPAWN 用**自己的** `correlation_id` 登记 sticky：首轮若父 entry 还在，就跟父的首轮 worker，然后终身钉住该 worker；父结束、父 entry 已弹出，或父的首轮晚于子的首轮时，子仍走自己的 entry。SPAWN 不调用 `register_child_routing`，也不把父 id 当成自己的 sticky key。
- FORK 不是 AgentX 子代理。FORK 子会话共享父 entry，并由 `register_child_routing` / `release_child_routing` 保持该 entry；父 entry 不在时，FORK 按最少会话选 worker，且不为父 id 新建 entry。
- `join: true` 表示已重建父链等待子代理完成的 JOIN。`async_launched` 不建立同步 JOIN；没有可连接的父请求时也不会伪造 JOIN。JOIN 只决定依赖边，不改 sticky：等待中的子代理仍是 SPAWN，不共享父 entry。
- `trace-causal` 以 `max_concurrency` 作为 sticky worker 数。整张根图完成、早停、失败或取消退出时，统一释放该图遗留的 routing entry；FORK 的引用在子分支离开时释放。共享 routing 规则由 core 模块承担，不跨已结束的图保留 entry。

## ServeGen 与多模态

ServeGen language/reason/mm-image 配置的 `input` 指向一组官方 `chunk-*-trace.csv` 与
`chunk-*-dataset.json` 配对文件的目录。`servegen.repo` 指向固定提交的官方本地源码目录；
准备器校验官方 `construct.py`、`clientpool.py`、`workload_types.py` 的 SHA-256，再调用
`servegen.construct.generate_workload`。分布字符串由 `ast.literal_eval` 和数值检查解析，
不会执行官方 loader 中的 `eval`。运行需 `uv run --extra production-traces ...`。

```yaml
source: servegen
input: /local/ServeGen/data/language/m-large
model: {path: /local/Qwen2.5-tokenizer, context_tokens: 32768}
seed: 7
servegen:
  repo: /local/ServeGen
  category: language
  model: m-large
  duration_s: 3600
  rate_scale: 1.0
```

Reason 使用 `category: reason`、`model: deepseek-r1`。Hashed conversations 单独使用
`mode: hashed-conversations` 和 `input: /local/ServeGen/data/conversations/conversations_hashed.json`；
官方未公开可用于精确正文回放的 hash 块长度，因此只保留会话、轮次、时间和长度，标记
`prefix_blocks_known: false`，不能宣称还原 KV 命中。准备包以 `trace-causal` 回放同会话
轮次的完成依赖，后续 Turn 不能先于前一 Turn 发送。

`mm-image` 使用 `category: multimodal`、`model: mm-image`、`processor_path: /local/Qwen-VL-processor`
和 `endpoint: chat` 或 `responses`。准备器生成真实 PNG data URI，分别放入标准
`/v1/chat/completions` 的 image_url 或 `/v1/responses` 的 input_image 请求。来源目标
`target_image_tokens` 与本地 processor 估算的 `processor_image_tokens` 分开存入 metadata；
服务端 usage 仍由实测记录，不能由二者替代。当前未提供准确 Qwen-VL 模型、processor 和真实服务，
因此图片 token 展开、KV 命中和尾延迟尚未做 vLLM/SGLang 实测验收。MiniMax-H3 不在本轮范围。

## HF Mooncake 轨迹

上面的 FAST'25 Mooncake 是 `dataset prepare-trace` 的 `source: mooncake`：本地 JSONL
`{timestamp,input_length,output_length,hash_ids}`，512-token hash 文本块，completion 快照，
Normalization Plugin `mooncake`。本节是另一个产品，对应 AIPerf
[#1561](https://github.com/ai-dynamo/aiperf/pull/1561) 的 `mooncake_hf` /
`trajectory_to_mooncake`（merge `15585512a97840d8bb38966121aaa96326b48711`）。
实现基线是 tip `6e675c14246133fb991d823ec4795bf8dbc36c7f`。不改 `standard-window-v13`，
也不改 `serving-goodput-v2`。

一条 HF 行（或本地 JSONL 行）是一条完整轨迹，也是一个 Session。Plugin `mooncake_hf`
在每个 `role == assistant` 的消息前做一次 chat 请求，包括只有 `tool_calls`、没有文本的
assistant。该步的 `messages` 是这个 assistant **严格之前** 的记录前缀。目标 assistant
本身，以及最后一条 assistant 之后的 tool 结果，都不会再变成一条生成请求。前缀在准备阶段
就写成 `context_mode: snapshot` 的完整 OpenAI `messages`，走 `openai-chat`，不走
`openai-completions` / tokenize-prompt 的整数 prompt。后一步的前缀里保留记录中的
assistant 和 tool 消息。实测回复只进入本次测量，不会写进后续前缀；工具不会被执行，
记录里的 tool 消息按数据回放。

`output_length` 是这一整条轨迹的一个正整数，每个 assistant 步都用同一个发送预算，
不是每步记录下来的回答长度。它也可以来自 `extra.max_tokens` 或
`extra.max_completion_tokens`（`output_length` 优先）。这三个字段都缺省时，发送预算
用 Executor 的 `max_tokens`。`extra` 里的 `max_tokens`、`max_completion_tokens`、
`stream`、`stream_options` 不会进请求体，因为 Executor 拥有 `model`、`max_tokens` 和
`stream`。`extra` 若包含 `messages`、`input`、`model` 或 `tools`，准备直接失败。
其余 `extra` 字段按原样附在每个快照上。本路径不提供逐请求时间戳，`trace-timeline`
和 fixed-schedule 不适用：Selector 会因缺少 `created_at`，并且一条轨迹有多个 Turn，
拒绝这条路径。`stop.session_count` 按轨迹（Session）计数，过滤之后的一行算一条。
闭环调度没有单独的 request 条数停止键；`duration_s` 或取消可以在后续 step 发送前结束，
未执行的 Turn 不会写成失败请求。`created-turns` 需要 `created_at`，本路径不提供。

Loader 仍是 `hf-datasets`。仓库不给语料做硬编码注册；运行时填写 Hub 仓库或本地文件。
`hf-datasets` 没有隐式 split，必须写明。AIPerf `mooncake_hf` 的默认 split 是 `test`。
单个本地 JSON/JSONL 在 json builder 里只有 `train` split，所以
[`examples/mooncake-hf-trajectory.yaml`](../examples/mooncake-hf-trajectory.yaml)
使用 `split: train`。Hub 上带 test split 的仓库应写 `split: test`，例如
[`trace-commons/agent-traces`](https://huggingface.co/datasets/trace-commons/agent-traces)
（示例语料，不是固定 pin；一行需能映射成一条 `messages` 轨迹）。

未映射的列使用规范名 `session_id`、`messages`、`tools`、`output_length`、`extra`。
`field_mapping` 把这些目标指到点分源路径；`extra.<param>` 从另一条路径写入请求参数，
`null` 不写入。`filters` 是 `{路径: 字符串}`，大小写敏感，在映射之前作用于原始行。
比较使用 `str(value)`，或无空格的 compact JSON（`orjson`）。因此整数写成 `"1"`，
布尔写成 `"True"`（`str(True)`）或 `"true"`（JSON），空值写成 `"None"` 或 `"null"`，
列表和对象写成 compact JSON，例如 `"[1,2]"`、`"{\"b\":1}"`。YAML 里的过滤值必须是
字符串，数字和布尔要加引号。路径不存在则失败。空 `messages`、没有 assistant、
assistant 在下标 0、以及选中行之间重复的 `session_id` 都失败。缺省 `session_id`
变成 `hf-row-{source_order}`；整数会转成十进制字符串。

消息对象使用 OpenAI `role`。本插件不把 ShareGPT 的 `from` 翻译成 `role`。
不设置 `mooncake_hf` 时，FAST'25 `prepare-trace` / `normalization/mooncake` 以及
既有 agent 插件保持原样。准备缓存身份已经包含 normalization 插件名、settings 和实现
摘要（`cache_key`，`FORMAT_VERSION` 仍为 1），所以 `mooncake_hf` 不会被当成 FAST'25
hash 包或 tokenize-prompt 包。这条轨迹本身不测量、也不声称 KV 命中；`prefix_cache_*`、
`token_cache_*` 与 `theoretical_prefix_hit_rate` 仍是三条独立来源。

下面只说明 Hub 写法。`filters` 的值必须与该仓库单元格的大小写一致，这里不核对其枚举。

```yaml
loader:
  plugin: hf-datasets
  settings:
    dataset: trace-commons/agent-traces
    split: test
normalization:
  plugin: mooncake_hf
  settings:
    field_mapping:
      extra.temperature: metadata.temperature
executor:
  plugin: openai-chat
scheduler:
  plugin: session-closed-loop
```

本地夹具与过滤示例见 `examples/mooncake-hf-trajectory.yaml`。同一 Session 的 Turn
由现有执行引擎串行发送；`max_concurrency` 允许不同 Session 并发。

## 已知测量边界

匿名 hash 与合成文本只能用于 serving 时序、长度和已知块复用测试。真实语义依赖的 speculative
decoding、MoE routing、stop sequence 与回答质量不能据此推断。BurstGPT/Azure 无 hash 前缀信息；
ServeGen mm-image 的视觉 token 数依赖具体 processor 和后端实现。Run 的正式结果仍只写 SQLite。

以下是 **2026-09-21 旧随机正文生成实现**的历史准备边界微基准，不是当前确定性生成器的性能
验收。本机同一批 20 条官方 Qwen To-C 记录（各五次中位数，含来源 JSONL 或准备
Parquet 读取）中，旧 Run 内链式 hash 合成耗时约 54.9 ms CPU，新 Run 内准备包映射约
2.4 ms CPU；Python traced peak 分别约 0.43 MiB 与 2.08 MiB。新方案另有一次性离线准备约
2.05 s、进程最大 RSS 约 245 MiB。这个历史对照只检验当时准备边界的客户端开销，不能替代
当前生成器的离线性能、真实服务并发、KV 命中和尾延迟验收。
