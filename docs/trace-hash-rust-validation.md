# Rust hash 正文生成：当前验证与历史性能记录

## 当前确定性生成器（2026-10-27）

当前实现使用 `scoped_seeded_v1` / `sha256-chacha8-v1`。固定 tokenizer 后，块内容由
`seed`、稳定的 `hash_scope`、`hash_id` 与 `block_tokens` 决定，与 worker 数、队列容量、缓存状态
和访问顺序无关。AgentX 的 scope 使用源根身份，完整块和不同长度尾块分别缓存；同一完整块
保留共享 token 前缀，不承诺不同长度尾块互为前缀，也不承诺与官方相同 seed 的文本逐字节一致。

生成器检查实际 tokenizer 的稳定特殊 token 边界，用 `tokenizers` 0.22.2 校验每个块，并在
拼接完成后对整条 prompt 再次验长。没有合适边界时明确失败。目前通过的 tokenizer 范围是
实际 Qwen2.5 tokenizer 与本地训练的非 Qwen ByteLevel BPE tokenizer；未验证任意 tokenizer，
也未用这些检查证明真实模型服务的 KV 命中或性能。

准备 manifest 记录本项目算法、四项 key、tokenizer fingerprint/version、缓存上限和
`hits` / `misses` / `partial_blocks` / `peak_cache_bytes`。输入文件记录实际绝对路径与 SHA-256；
`upstream.uri` 使用调用者的 `source_uri`，未提供时使用实际本地文件 URI；
`upstream.declared_revision` 是调用者声明的来源版本，不表示完成了上游版本核实。
配置与来源语义见 [生产 Trace 使用说明](production-traces.md)。

本轮生成器功能验证覆盖：

- 不同 seed、1/2/4 workers、不同队列容量、冷/热缓存、访问顺序与根作用域重访。
- 完整块共享前缀、完整块和尾块共用 hash ID、16/64/512-token 块及 200,000-token 拼接验长。
- 非 Qwen tokenizer、无稳定边界时拒绝、缓存预算失败不发布、生产线程失败通知和资源关闭。
- 两组 Python 针对性测试合计 **36 passed、3 skipped**；跳过项是缺少 Pillow 的既有多模态测试。
  `uv lock --check`、Rust workspace 的 debug/release tests、格式检查和 `clippy -D warnings` 均通过。

AgentX 的链拆分、区间完成关系、SPAWN/JOIN 与源时间字段也已做独立解析审计。既有 20-root
256k 样本含 3,055 个 `n` / `s` 模型请求及 65 个 subagent marker：模型请求逐根守恒，源路径、
身份、输入输出长度和 hash ID 序列一致，`validate_graph` 通过；JSONL 首 root 的 129 个模型
请求也通过。marker 不发 HTTP，不计入模型请求分母。此项未生成正文或发送请求，不能当作
整份样本的完整准备或真实执行验收；其中三条来源 `out == 0` 的请求保留原始零值。当前准备包
版本 2 分开保存 `source_output_tokens=0` 与 `requested_output_tokens=1`，调整行记录
`adjustment_reason=agentx_min_output_tokens`，manifest 的 `output_token_adjustments` 汇总数量。
这是官方最小可发送预算规则，不能推断该源请求失败或改写实测 usage。专门的 HTTP→SQLite
用例已验证来源 0、reference 0、请求预算 1 与返回 usage 的分离。证据位于本机仓外样本目录的
`agentx-full-coverage-2026-10-27/`，含源 SHA-256、逐根结果、数值边界检查和 parser 文件指纹。

官方目录当前列出的 full 与 256k 两份发布各有 393 roots；两份**完整发布尚未在本地验收**。
Hugging Face 元数据 API、Parquet 分发 API 和已知固定版本 `traces.jsonl` 的 HEAD 均连接超时，
完整文件大小与当前 revision 未确认。目录统计和 20-root 样本均不能代替全量文件的本地校验。
相关设计边界见 [AgentX 集成影响评估](research/agentx-integration-impact-2026-10-26.md)。

**当前确定性生成器尚未完成同条件的离线吞吐、CPU 和峰值内存对照验收。** 新实现改变了随机流、
任务排队、缓存键及整段验长开销，下面的历史性能数字仅描述旧实现，不构成本轮性能通过证据。

## 旧随机生成器的历史性能数据（2026-09-21）

在同一台 10 核、16 GB macOS 主机上，使用同一个本地 Qwen2.5 tokenizer、
`tokenizers` 0.22.2、Parquet Zstd writer、`queue_capacity: 4096` 和相同输入比较。
计时覆盖来源读取、hash 正文生成、逐行请求构造、Parquet 写入、校验与原子发布。
输入 token/s 用来源 `input_length` 总和除以完整准备墙钟时间；CPU 是进程所有线程的
累计 CPU 时间，RSS 是进程峰值。当时的旧 Python / Rust 随机采样实现不保证生成文本或
Parquet 字节相同；这个限制不用于描述上文的当前块生成契约。

旧 Python 基线使用替换前 `trace_sampler.py` 的本地快照，通过相同
`prepare_trace` 调用。官方切片是 Qwen To-C 文件前 101 条原始记录，共 169,844 输入
token；压力文件按其官方字段结构生成，每条 200,000 输入 token、1 输出 token。
高复用 1,000 条使用相同的 12,500 个 hash；低复用每条使用新的 12,500 个 hash。
数据与测量脚本位于仓库外
`/Users/zcw/Downloads/perf-benchmark-official-trace-samples-2026-09-21/`。

| 输入和实现 | workers | 墙钟秒 | 输入 tokens/s | CPU 秒 | 峰值 RSS GiB | Parquet MiB | hash 命中率 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 官方 Qwen 101 条，旧 Python | 8 | 1.81 | 94K | 1.62 | 0.27 | 0.57 | 未记录 |
| 官方 Qwen 101 条，旧 Rust 随机生成器 | 8 | 1.27 | 134K | 3.20 | 0.55 | 0.57 | 20.4%（2,179 / 10,665） |
| 200K × 1,000 高复用，旧 Python | 4 | 10.78 | 18.55M | 10.56 | 1.53 | 6.48 | 未记录 |
| 200K × 1,000 高复用，旧 Rust 随机生成器 | 4 | 9.74 | 20.54M | 11.18 | 1.66 | 6.48 | 99.9%（12,487,500 / 12,500,000） |
| 200K × 100 低复用，旧 Python | 8 | 83.34 | 240K | 86.40 | 1.78 | 80.38 | 0% |
| 200K × 100 低复用，旧 Rust 随机生成器 | 8 | 29.49 | 678K | 226.47 | 1.85 | 80.35 | 0% |
| 200K × 1,000 低复用，旧 Rust 随机生成器 | 4 | 507.56 | 394K | 2,034.30 | 2.65 | 803.63 | 0% |
| 200K × 1,000 低复用，旧 Rust 随机生成器 | 8 | 397.38 | **503K** | 3,120.22 | 2.79 | 803.60 | 0% |

旧 Python 的完整低复用运行在约第 340 条时因采样器达到固定重试上限而失败，
没有发布目录，因此不存在可比较的完整 Python 吞吐。旧 Rust 的对应 8 线程运行完成
了全部 1,000 条；共享 hash 缓存已分配容量峰值约 1.83 GB，低于默认 4 GiB 上限。
当时高复用 Rust 的完整发布比同负载 Python 快约 9.7%；低复用 100 条切片快约 2.8 倍。

`503K 输入 tokens/s` 是此主机 8 个旧 Rust 生产线程下的历史完整离线准备结果，
并非 30 线程官方 replayer 声称的在线回放 QPS，也不能用于推断服务端吞吐、KV 命中或
尾延迟。AgentX 与 Mooncake 的真实样本用于结构、作用域、尾块和 token 长度验收；
它们的原始规模与 Qwen 不同，不能把上述 Qwen 吞吐直接套用到 64 或 512-token 块。
