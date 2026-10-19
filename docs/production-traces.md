# 生产 Trace：先准备，再回放

`perf-benchmark dataset prepare-trace` 在 Run 外读取本地官方文件，合成请求正文，校验长度，原子发布
`data.parquet`、`manifest.yaml` 和可编辑的 `input.yaml`。Run 的 Loader 只读发布后的 Parquet；
六个来源各有自己的 Normalization Plugin。Selector 负责 timeline/causal 选择，Scheduler 负责到达时间和依赖。
这避免在测量前的 Run 准备阶段对每个请求生成随机 token。

## 获取和固定原始数据

将数据下载到仓库外。保存来源提交或 release、完整文件 SHA-256 和 tokenizer 版本；准备命令也把
输入文件 SHA-256、tokenizer fingerprint、行数和上游生成器版本写入 manifest。本次核验的官方
代表性样本及字段清单在本机未跟踪目录
`/Users/zcw/Downloads/perf-benchmark-official-trace-samples-2026-09-21/manifest.json`；这些样本
不是项目内的人造 fixture。完整数据由使用者按以下位置下载：

| 来源 | 官方位置 | 准备输入 | 时间单位 / 缓存边界 |
| --- | --- | --- | --- |
| AgentX | [256K WEKA](https://huggingface.co/datasets/semianalysisai/cc-traces-weka-062126-256k/tree/8fecd2fc56694469f758f0afbbb6335ad3043740) 的 `traces.jsonl` | JSONL 或 Parquet WEKA 记录 | 会话内相对秒；64-token hash，根会话隔离；根到达间隔由 `root_interval_s` 合成 |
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
`uv run perf-benchmark run /local/run.yaml`。输出 token 目标固定，`input+output` 超过目标上下文
立即失败，不截断。受测服务的 usage 是实测；来源 token 数是准备阶段使用的目标或估计。

Qwen / Mooncake / AgentX 文本块生成在 corpus 的 Rust `_native.TraceHashInflator` 中，采用
[trace-replayer](https://github.com/blitz-serving/trace-replayer/tree/84c9193ac67ebbf0e08db161bc9b048d597c2f80)
Apache-2.0 的 `token_sampler.rs` / `dataset.rs` 语义移植：Qwen2/2.5 特殊 token、解码后再编码
校验精确块长、Rust 多线程有界完整块队列、按 hash ID 缓存完整块、部分尾块按需由生产线程生成
并更新该 ID。默认完整块队列容量对应约 1M token，可用 `queue_capacity` 调整。
三个 hash 来源的每个采样块都会重新编码校验长度；和官方常规回放路径一样，拼接完成后
不再对每条 prompt 整段重新编码。准备器会拒绝同一 hash ID 先作为尾块、后来作为完整块复用而造成的
长度冲突。共享缓存按 Rust 分配容量计数，默认最多 4 GiB，达到上限时准备失败且不发布目录；
可用 `cache_max_bytes` 调整。`workers` 是 Rust 生产线程数；采样和拼接期间释放 Python GIL。
待消费队列另受 `queue_capacity` 限制。准备包 manifest 记录 Rust 生成器、上游提交、
tokenizers 0.22.2、缓存上限和 hash 命中统计。对大量长上下文数据，应先用代表性切片测量
完整准备时间和峰值内存，不能仅用生产线程数推断吞吐。
按来源分别使用 16、512、64 token 块，AgentX 每个根会话有独立缓存。准备采用随机采样；
稳定的可复现实验应重复使用同一个发布包和 manifest，不重新生成。
当前 10 核主机上的 Python/Rust 同输入对照、200K × 1,000 高低复用压力结果与
内存数据见 [Rust hash 正文生成验收](trace-hash-rust-validation.md)。

### 文本块生成的来源边界

| 来源 | 是否使用 hash 文本块生成 | 原因 |
| --- | --- | --- |
| Qwen-Bailian | 是，16-token 块 | 同一 trace 中的 hash ID 保留请求间的前缀复用。 |
| Mooncake FAST'25 | 是，512-token 块 | 官方 trace/replayer 使用 512-token 块；不能沿用 16-token 切块。 |
| AgentX | 是，64-token 块 | hash ID 仅在同一根会话内有效；根会话间重置缓存。原始 Claude 内容及服务端 tokenizer 不可得，本地目标模型生成的 token 长度是回放近似。 |
| BurstGPT、Azure 2024 | 否 | 只有请求长度、时间及部分会话字段，没有可恢复前缀复用的块 hash；仅按长度合成正文。 |
| ServeGen language/reason/mm-image | 否 | 官方生成器输出统计合成的请求参数；mm-image 的模态 token 数还需另行生成可发送图片。 |
| ServeGen hashed conversations | 否 | `input_tokens` 的元素数与 `input_token_count` 不对应固定块大小，官方未提供可照搬的块边界；只保留会话/依赖结构。 |

ServeGen 另有 `data/offline/trace_a`–`trace_c`，官方说明包含全局 16-token hash，
但它们属于**整批提交**的离线作业，没有逐请求到达时间，且 content-hash 文件没有输出长度。
它们可复用块采样器，但不能直接当作当前在线 trace 回放输入。

AgentX causal 准备配置另加 `mode: causal` 与 `root_interval_s: 1.0`，运行选择
`trace-causal` Selector/Scheduler，并配置 `max_active_sessions`、`max_concurrency`。
嵌套子代理与会话内相对时间来自 WEKA；依赖边是 `reconstructed_weka`，不是原始工具事件。

Causal 行携带 sticky 身份，对齐 AIPerf #1567（`d1f80b6f04`）与 agentx-harness #52：

- `correlation_id` 是该分支自己的会话 id（`agentx:{root}:{branch}`）。主分支没有父级。
- `parent_correlation_id` 是直接父分支的 `correlation_id`。它只出现在子代理上，不能单独用来区分 SPAWN 与 FORK。
- 子代理的 `branch_mode` 是 `spawn`。SPAWN 用**自己的** `correlation_id` 登记 sticky：首轮若父 entry 还在，就跟父的首轮 worker，然后终身钉住该 worker；父结束、父 entry 已弹出，或父的首轮晚于子的首轮时，子仍走自己的 entry。SPAWN 不调用 `register_child_routing`，也不把父 id 当成自己的 sticky key。
- FORK 不是 AgentX 子代理。FORK 子会话共享父 entry，并由 `register_child_routing` / `release_child_routing` 保持该 entry；父 entry 不在时，FORK 按最少会话选 worker，且不为父 id 新建 entry。
- `join: true` 表示父分支等待该子代理完成（来源状态不是 `async_launched`，对应 SPAWN_JOIN）。`join: false` 是异步启动。JOIN 只决定依赖边，不改 sticky：等待中的子代理仍是 SPAWN，不共享父 entry。
- `trace-causal` 以 `max_concurrency` 作为 sticky worker 数。早停、尚未走到末轮的 entry 留到本次 run 结束，本路径不做 eviction。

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

## 已知测量边界

匿名 hash 与合成文本只能用于 serving 时序、长度和已知块复用测试。真实语义依赖的 speculative
decoding、MoE routing、stop sequence 与回答质量不能据此推断。BurstGPT/Azure 无 hash 前缀信息；
ServeGen mm-image 的视觉 token 数依赖具体 processor 和后端实现。Run 的正式结果仍只写 SQLite。

本机同一批 20 条官方 Qwen To-C 记录的准备映射微基准（各五次中位数，含来源 JSONL 或准备
Parquet 读取）中，旧 Run 内链式 hash 合成耗时约 54.9 ms CPU，新 Run 内准备包映射约
2.4 ms CPU；Python traced peak 分别约 0.43 MiB 与 2.08 MiB。新方案另有一次性离线准备约
2.05 s、进程最大 RSS 约 245 MiB。这个对照只检验准备边界的客户端开销，不能替代真实服务
并发、KV 命中和尾延迟验收。
