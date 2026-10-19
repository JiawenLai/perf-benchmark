# Corpus 生成性能：实现依据与对照

2026-09-23，研究用户提供的本地源码快照。AISBench 为 `0317fde`，EvalScope 为
`0e383e5f`；其余三个目录没有 Git 元数据，结论只针对这些本地文件，不代表最新上游。

## 参考实现

| 工具 | 源码入口 | 观察与取舍 |
| --- | --- | --- |
| AISBench | `ais_bench/benchmark/datasets/synthetic.py`，`SyntheticDataset` | tokenid 的公共前缀只采样、解码一次，后续拼接独立解码的尾部；复用这一语义。 |
| EvalScope | `evalscope/perf/plugin/datasets/random_dataset.py`，`build_messages_parallel` | 父进程准备采样计划，spawn worker 各加载一次 tokenizer，按索引恢复顺序；自动并发有长文本/总工作量门槛。借鉴有界工作块与顺序稳定；本次使用已有 Rust tokenizer 批接口，未增加 Python 进程池。 |
| vLLM | `vllm/benchmarks/datasets/datasets.py`，`RandomDataset` | 预采样长度和 offsets，NumPy 构造 ID 序列，前缀只生成一次；decode/re-encode 处理 BPE 长度变化。保留本项目的完整 chat template 精确定长校验，不引入其可接受长度偏差的规则。 |
| GuideLLM | `src/guidellm/data/tokenizers/huggingface.py`、`data/builders.py` | tokenizer 实例懒加载后复用；预处理仍有逐条 encode/decode。本项目生成调用内已持有同一个 tokenizer，不增加全局模型缓存。 |
| AIPerf | `src/aiperf/dataset/generator/prompt.py`，`initialize_prefix_pool` | 保存前缀 ID 池及已解码的前缀文本；语料初始化使用线程池。借鉴前缀复用，不缓存所有独立随机尾部。 |

## 已实现

- `string`：按 A 重复次数缓存完整模板的实际 token 数；最多 128 个整数键值对，正文不放入缓存。构造文本使用字符串重复，避免临时列表。
- `tokenid`：调用 fast tokenizer 的 Rust `decode_batch`，随后批量套 chat template/tokenize；使用底层库的并行能力，遵守 `TOKENIZERS_PARALLELISM` 环境设置，不修改全局线程配置。公共前缀只 decode 一次；全前缀请求也只计数一次。
- 合成批次最多 128 条，累计采样长度达到 65,536 后停止收集。最后一条可跨过该阈值，因此 token 工作量上界为阈值加一条请求；不会全量物化整个数据集。token 数不是字节内存上限。
- `random/seed/profile`：公共前缀按类别、组号、采样长度复用。缓存最多 32 项，只保留长度不超过 4,096 个采样 ID 的前缀，命令结束释放。
- 精确定长修复：初始空正文沿用已计算的长度，消除重复 decode/模板计数；仍最多 32 次长度判定，达不到目标就失败。
- RNG 采样仍在同一顺序的串行计划中进行，批次划分不改变请求顺序、seed、正文或输出目标。随机尾部没有逐 token 解码后拼接，以免改变 BPE/字节解码结果。
- 生成包的持久化缓存继续包含配置、tokenizer 指纹、来源身份和文件完整性校验。本次输出逐行一致，不需要使已有有效生成包失效。

## 测量

同一台 macOS、同一本地 `repository/tokenizer/qwen3-5`，关闭 thinking，seed=42，输出目标
128。每种模式运行三次，报告中位数。直接调用生成函数并写入新的临时目录，绕过生成包缓存；
tokenizer 加载与指纹计算在计时前完成。纯生成计时包含 Parquet/manifest 写入，不包含画像。

| 负载 | 优化前纯生成 | 优化后纯生成 | 观察 |
| --- | ---: | ---: | --- |
| string：1,000 条，固定重复 2,048 个 A | 1.345 s | 0.0208 s | 约 65 倍；主要来自相同长度复用，不代表所有分布都有此增益。 |
| tokenid：1,000 条，2,048 ID，公共前缀 1,024 ID | 3.322 s | 1.249 s | 约 2.7 倍。 |
| random：100 条，完整模板 2,048 token，前缀 512 ID、2 组 | 1.233 s | 1.181 s | 变化小，未据此认定有稳定显著增益。 |

三次原始耗时（秒）：

| 模式 | 优化前 | 优化后 |
| --- | --- | --- |
| string | 1.6914, 1.3450, 1.3364 | 0.2730, 0.0208, 0.0201 |
| tokenid | 3.3178, 3.6041, 3.3222 | 1.4500, 1.2425, 1.2486 |
| random | 1.2541, 1.2141, 1.2327 | 1.1805, 1.2680, 1.1780 |

每种模式的全部 Parquet 行转换为 `json.dumps(rows, sort_keys=True)` 后，优化前后
SHA256 分别一致：

- string：`9b397042cdff1c8b7cfc953d35e3eb72a0ea9445308e6553c5bdfa83c0580361`
- tokenid：`d3bc045994b709cdf2fb92c10c52326ed0b845ef38359a785ab02e341bf68fca`
- random：`f015e59b1b9a23a7c7414fbb5f3ef31e4fe44e09ddff05b8c0c39121f86d1cc5`

优化后另行测量 **生成＋重新加载、校验和完整画像**，中位数为 string 4.06 s、tokenid
15.24 s、random 2.95 s。画像、统计与序列化仍占较大比重，因此纯生成提速不能套用到整个
CLI；这些数字也不包含进程启动、tokenizer 加载、生成缓存校验和最终输出目录复制。
本次没有测量峰值 RSS，内存说明是代码中的工作量边界，不是实测内存结果。

复测命令（请独占运行，不与 pytest 或其他性能任务同时运行）：

```bash
PYTHONPATH=. uv run python tests/performance/benchmark_corpus_generation.py \
  --tokenizer repository/tokenizer/qwen3-5 --output /tmp/corpus-generation.json

PYTHONPATH=. uv run python tests/performance/benchmark_corpus_generation.py \
  --tokenizer repository/tokenizer/qwen3-5 --analyze --output /tmp/corpus-generation-and-profile.json
```

行为测试覆盖串行参考采样与不同批次边界的一致性、零/部分/全前缀、模板实际长度、跨批次
重复计数复用、分组前缀复用及异常脱敏；真实 Qwen 的逐行对照补充了单元测试 tokenizer。

## 2026-10-19：embedding/rerank 首次生成

后续实现了保留模型 decode 后处理的有界采样和批量实际 token 计数。新旧完整生成包逐文件哈希一致，
独立重算 token 数一致；五轮首次生成入口中位耗时分别减少 38.19% 和 36.31%，进程峰值 RSS 增加。
原生 decode 替换因绕过模型后处理而未采用，`fit_input` 算法未修改。
完整口径、原始耗时、内存对照与复测命令见
[首次文本生成验证](text-generation-performance-2026-10-19.md)。
