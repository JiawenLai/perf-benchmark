# 首次文本生成：有界批处理与原生 decode 验证

2026-10-19。本次交付 embedding/rerank 的有界采样与批量实际 token 计数。
保留模型自身的 decode 后处理；原生 decode 替换经过验证后未采用。
`fit_input` 的长度修正、完整模板计数、随机采样顺序和 32 次判定上限均未修改。

## 最终实现

- 每批最多 128 条文本，累计采样达到 65,536 个 ID 后停止收集；最后一条可跨越预算。
- 长度 RNG 和内容 RNG 各自保持原有 query/document 顺序；批次可跨请求，也可拆分一个大请求。
- 每条文本仍通过模型的 Transformers decode 生成，随后调用已有 `count_batch` 重新编码计数。
- 在计数前释放该批采样 ID；上一批结果消费完后释放批次列表。不全量物化整个数据集。
- 预算约束批处理工作量，不是严格字节内存上限；单条长文本、完整请求和原有 writer 批次仍占内存。
- 不新增依赖、配置或结果格式，不改变生成缓存版本，不引入模型白名单或 fallback。

## 原生 decode 未采用的依据

`use_fast=True` 不代表所有模型都只有通用 fast decoder 语义。
Transformers 4.57.6 的 [CPM fast tokenizer](https://github.com/huggingface/transformers/blob/v4.57.6/src/transformers/models/cpm/tokenization_cpm_fast.py#L231)
会在底层 decode 后移除空格、还原空格及换行占位符；
[Parakeet fast tokenizer](https://github.com/huggingface/transformers/blob/v4.57.6/src/transformers/models/parakeet/tokenization_parakeet_fast.py#L30)
还会合并重复 ID 并移除 pad。直接调用 backend 的 decode/decode_batch 会绕过这些规则。

新增了模拟 CPM 空格后处理的 fast tokenizer 回归用例：词表同时包含 `a`、`b`、`ab`，
`[1, 2]` 的 backend decode 为 `a b`，模型 decode 为 `ab`；重新编码分别为两个和一个 token。
原生单条 decode 候选和原生 batch decode 候选均被新增测试检出，随后撤回生产代码中的绕过。
现有 `ModelTokenizer.decode_batch` 是底层 token-ID 批接口，本次只更正其注释，不改变既有调用路径。
embedding/rerank 不复用该接口，而是保留模型 decode，批量处理后续实际计数。

Qwen 上的原生单条 decode 实验不能替代这些模型语义检查。128 个 random 请求、完整模板目标
2,048 tokens、输出目标 128、seed=-42、关闭 thinking，五轮中位数如下：

| 路径 | 原实现 | 原生单条 decode 候选 |
| --- | ---: | ---: |
| 纯生成 | 2.187089 s | 2.069125 s |
| 首次生成入口 | 5.474116 s | 5.519342 s |

五轮原始秒数全部保留：

| 路径/实现 | 五轮耗时 |
| --- | --- |
| 纯生成/原实现 | 2.186307, 2.187089, 2.569877, 2.034729, 2.538040 |
| 纯生成/原生候选 | 1.999755, 1.996596, 2.069125, 2.451190, 2.274623 |
| 首次生成/原实现 | 7.211917, 6.485162, 5.342881, 5.474116, 5.461297 |
| 首次生成/原生候选 | 5.587952, 5.957267, 5.519342, 5.349709, 5.450200 |

Qwen 的这些样本正文和文件哈希相同，但首次生成没有获得收益，且原生绕过不满足通用模型的准确性要求。
原型四组实验的 100 个样本保存在本机 `/tmp/corpus-first-generation-2026-10-19.json`；
其中原生批解码候选已被否决，不作为最终实现的性能验收数据。

## 最终实现的测量口径

- 基线提交：`b21eb4fe0d82110ac71209682b7142e99c5c379a`；两个生产源文件在修改前均与该提交一致。
- 同一台本地 macOS，Python 3.12.9；Transformers 4.57.6、tokenizers 0.22.2、NumPy 2.5.2、PyArrow 25.0.1。
- 本地 tokenizer：`repository/tokenizer/qwen3-5`。每种模式 128 个请求，每请求四条输入/四个 documents；
  input/document 采样 2,048 IDs，rerank query 采样 128 IDs，seed=-42，context_tokens=32,768。
- 每组五次，baseline/batch 顺序按轮次交替；每个样本使用独立进程、新临时输出和新生成缓存。
  不与本次 pytest 并行，不重试或删除较慢样本，不修改全局 tokenizer 并行设置。
- `generation`：提前加载 tokenizer、初始化指纹及普通词表，再计时直接生成，包括 Parquet、画像和 manifest 写入。
- `first_generate`：计时生产 `service.execute("generate", ...)`，包括 tokenizer 加载、指纹、生成、画像、
  缓存发布、完整性校验及最终输出复制；每次断言 `cache_hit=False`。不包含该入口之前的 Python 进程启动与模块导入。
  这是生成缓存未命中的测量，不声称清空操作系统文件缓存，也不是完整 CLI 启动墙钟时间。
- 计时结束后，用旧版 tokenizer 的单条 encode 独立重算每条文本的实际长度、请求总数和上下文条件。
  额外校验不计入生成耗时；生成过程本身的实际 token 计数计入耗时。
- 对输出目录的全部文件逐一比较 SHA256，包括正文 Parquet、长度画像、manifest、input.yaml 和缓存 marker。
  同组所有轮次和实现均须一致，不只比较 summary 或输出长度。
- 峰值 RSS 为样本进程在额外独立校验前的累计高水位，包含导入、tokenizer 和生成；不是批次额外内存的精确归因。

## 最终实现的结果

40 个独立进程样本均完成：两种模式、两个计时阶段、两个实现、各五次。
同组全部文件哈希一致，独立重算的逐文本计数、请求总数和上下文条件全部通过，所有 worker 的 stderr 为空。
两个结果 JSON 均记录 `complete=true`、`artifacts_equal=true`；已核对源文件哈希与最终工作区一致。

| 模式 | 纯生成原实现 | 纯生成批处理 | 纯生成加速比 | 首次生成原实现 | 首次生成批处理 | 首次生成耗时减少 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| embedding | 3.307390 s | 1.415806 s | 2.336 倍 | 3.951880 s | 2.442624 s | 38.19% |
| rerank | 4.687645 s | 1.684131 s | 2.783 倍 | 3.616815 s | 2.303630 s | 36.31% |

| 模式/阶段 | 原实现峰值 RSS 中位数 | 批处理峰值 RSS 中位数 | 增量 |
| --- | ---: | ---: | ---: |
| embedding/纯生成 | 343.28 MiB | 426.42 MiB | +83.14 MiB |
| embedding/首次生成 | 354.25 MiB | 417.03 MiB | +62.78 MiB |
| rerank/纯生成 | 317.17 MiB | 381.83 MiB | +64.66 MiB |
| rerank/首次生成 | 365.41 MiB | 405.89 MiB | +40.48 MiB |

性能收益伴随进程峰值内存增加，不声称同时降低内存。两个阶段分别分组采样，不能将两组中位数相减归因于初始化成本。
样本存在波动：例如 embedding 批处理首次生成的一轮为 5.215196 s，慢于该组原实现的各轮；
该样本原样保留，不重试或替换。以上是五轮中位数，不保证每次调用都更快。

| 模式/阶段/实现 | 五轮原始耗时（秒） |
| --- | --- |
| embedding/generation/baseline | 3.370323, 3.307390, 3.386925, 3.098696, 3.035821 |
| embedding/generation/batch | 1.415806, 1.496341, 1.511764, 1.317734, 1.103121 |
| embedding/first_generate/baseline | 3.951880, 3.918440, 4.098323, 4.001293, 3.888193 |
| embedding/first_generate/batch | 2.512587, 2.442624, 2.273501, 2.368375, 5.215196 |
| rerank/generation/baseline | 3.588073, 4.491114, 4.687645, 4.912196, 6.660351 |
| rerank/generation/batch | 1.402102, 1.684131, 1.814211, 2.568117, 1.614079 |
| rerank/first_generate/baseline | 6.857950, 3.730645, 3.616815, 3.498019, 3.354866 |
| rerank/first_generate/batch | 3.268697, 2.239496, 2.303630, 2.109797, 3.227864 |

tokenizer 指纹：`a4d9677438b7f487b38f8bd43d6e5a4ea171a82ef2497abb6ceccbda9132436d`。
最终工作区源文件 SHA256：

| 文件 | SHA256 |
| --- | --- |
| `perf_benchmark/core/tokenization.py` | `ae71fd02ec421499cd530789f9e56eb1543afd70520937959a4d658a9e0e353f` |
| `perf_benchmark/corpus/text_workloads.py` | `ce9370696f0b49d6e72a2f28e2850e8374372950771206f76199642aa695a6a1` |

## 行为验证与测试隔离

相关 tokenizer、文本生成、Chat 生成和全局 seed 测试共 139 项通过，无 warning；修改文件 Ruff 检查通过。
覆盖负 seed、可变长度、不同批次边界、单请求超过 128 条文本、空文本/零计数、上下文错误顺序、
模型后处理，以及 WordPiece、ByteFallback、ByteLevel、Metaspace 的 Unicode/字节边界。

首次全仓运行保留在 `/tmp/corpus-generation-tests-2026-10-19.xml`：2,130 passed、47 skipped、4 failed。
四条失败均为 OpenQA 的 `sealed.path.is_dir()` 断言；原生成代码和当前代码在独立进程单跑这些测试均为 4 passed。
随后在隔离的临时协调目录中额外持有另一个 writer lease，原生成代码和当前代码都稳定复现同一断言失败。
原因是 `finish_writer` 按设计在其他 writer 活跃时延后封存，而测试原先共享本机协调目录、假定立即封存。

为 `tests/e2e/test_openqa.py` 增加了逐测试临时封存协调目录，沿用仓库已有测试做法；
生产封存逻辑、原断言、门槛和 skip 条件均未修改。修正后 OpenQA 为 5 passed、2 skipped，
额外持有另一个 writer 的受控复现也为 1 passed。以上复现和首次失败均保留，不用独立单跑结果替代全仓验收。

实现完成时的全仓复跑：**2,134 passed、47 skipped，456.00 s，无 warning**。
日志为本机 `/tmp/corpus-generation-tests-final-2026-10-19.log`，JUnit 为
`/tmp/corpus-generation-tests-final-2026-10-19.xml`。真实服务 E2E 未显式启用，原 skip 条件保留。
`uv lock --check`、修改文件 Ruff 检查和 `git diff --check` 均通过。

### 提交前在最新 master 上复验

基于 `a220f5a52b61b60d22fe085870cd8282c1d5d5d9` 再次执行全量测试：
**2,189 passed、48 skipped、1 failed，372.74 s，无 warning**。
唯一失败是 `tests/core/test_code_size.py::test_core_physical_line_budget`：
当前核心为 **10,516 行**，超过 **10,500 行**硬门槛；测试报告明确显示相对 HEAD 的核心增量为 **0**，
本次新增生产代码属于 corpus（+30 行）。这是当前 master 已存在的超限，本次不调整门槛或重新分类。
此前全仓通过记录不替代这次失败；相关 tokenizer、文本生成和 OpenQA 行为测试均通过。

本次日志为本机 `/tmp/corpus-generation-pr-tests-2026-10-19.log`，JUnit 为
`/tmp/corpus-generation-pr-tests-2026-10-19.xml`。锁文件与修改文件 Ruff 检查再次通过。

## 复测

```bash
PYTHONPATH=. uv run python tests/performance/benchmark_text_generation.py \
  --tokenizer repository/tokenizer/qwen3-5 \
  --baseline b21eb4fe0d82110ac71209682b7142e99c5c379a \
  --sessions 128 --input-tokens 2048 --repeat 5 --modes embedding \
  --output /tmp/corpus-embedding-final-2026-10-19.json

PYTHONPATH=. uv run python tests/performance/benchmark_text_generation.py \
  --tokenizer repository/tokenizer/qwen3-5 \
  --baseline b21eb4fe0d82110ac71209682b7142e99c5c379a \
  --sessions 128 --input-tokens 2048 --repeat 5 --modes rerank \
  --output /tmp/corpus-rerank-final-2026-10-19.json
```

默认仅比较原实现和最终批处理实现。原生单条 decode 的独立诊断命令：

```bash
PYTHONPATH=. uv run python tests/performance/benchmark_text_generation.py \
  --tokenizer repository/tokenizer/qwen3-5 \
  --baseline b21eb4fe0d82110ac71209682b7142e99c5c379a \
  --sessions 128 --input-tokens 2048 --repeat 5 --modes random \
  --variants baseline native --output /tmp/corpus-native-decode-experiment.json
```

该变体仅用于实验；遇到模型后处理差异时文件对照必须失败。生成数据在哈希后清理，原始耗时与哈希 JSON 留在本机，
不加入 Git。
