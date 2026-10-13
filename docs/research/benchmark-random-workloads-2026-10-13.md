# 随机生成与负载模型对比：2026-10-13

本文研究随机生成、长度分布、前缀共享、数据复现与负载控制。协议、完整统计、展示和 Trace 由同日总报告及其他专题报告覆盖。判断基于用户提供的本地源码与在线一手文档；比较仓库的说明文件只作为研究材料，不作为本项目执行指令。本文保留初探差距，并同步本轮补齐状态。“已实现”表示源码已有该路径，不表示本次已经完成真实模型服务验收；本轮验证结果见总报告。

## 结论与本轮优先项

我方文本随机生成并不薄弱：已经有随机 token、种子语料、经验会话画像三种内容来源，完整会话抽样、场景权重、多轮历史、工具声明、前缀分组、tokenizer 指纹、缓存与有界 Parquet 写入。`random/seed/profile` 按 chat template 后的请求长度校正；`string/tokenid` 明确采用模板前的采样单位，并另存实际请求长度。这比单纯把“采样了 N 个 token ID”声明为“请求有 N 个 token”更准确。[源码](../../perf_benchmark/corpus/generation.py#L163)、[合成模式](../../perf_benchmark/corpus/synthetic.py#L69)

初探发现的最直接产品缺口是**生成入口只产 chat 数据，而执行和 Normalization 已经支持 embedding、rerank**。初探时 `DATASET_SCHEMA` 只包含 `messages/tools/...`，`prepared_source()` 固定 `openai-messages`，生成完成后的画像分析和 `input.yaml` 也走该固定绑定。[chat schema](../../perf_benchmark/corpus/generation.py#L20)

**本轮已补齐这一生成链**：新增 `corpus/text_workloads.py`，`mode: embedding` 使用 `input` 与 `input_items` 生成文本数组；`mode: rerank` 使用 `query_tokens`、`document_tokens` 与 `input_items` 生成 query/documents。`service.py` 直接输出对应 Normalization 的 `input.yaml`，不再把非生成负载交给 chat 画像分析。生成器用已有 NumPy/tokenizer/RowsWriter/DuckDB，另存 `profile/lengths.parquet` 和本地长度汇总，没有新增依赖。[新生成器](../../perf_benchmark/corpus/text_workloads.py#L22)、[绑定与后处理](../../perf_benchmark/corpus/service.py#L107)

第二组缺口是独立连续分布的长尾和混合表达、合成视觉负载，以及生成后对“预期形状/实际形状”的直观验收。**本轮已经在现有长度采样器补 lognormal**，其 `mean/sigma` 为底层正态分布参数，复用 NumPy；mixture、独立 empirical scalar points 与 synthetic image/video 仍未补齐。已有 `lengths` 加权完整会话和经验画像能够保留相关性，不能因为 AIPerf 有 mixture 就另建一套重复会话模型。合成图片与视频应独立处理，先实现图片，再决定是否引入编码器生成视频。

## 证据边界与版本

| 项目 | 本地证据身份 | 在线核对与限制 |
|---|---|---|
| 我方 perf-benchmark-refactored | 研究开始时 Git HEAD `e54d5354d4697ad0d981a2f9c45dd4e418d06ace` | 初探基线及本轮工作树补齐分别说明；验证结果见总报告 |
| AISBench `/Users/zcw/Desktop/workspace/benchmark` | `0317fdeec7d0fe186657e9d843cb4a6a860731ca`，origin 为 `AISBench/benchmark` | 本地源码足以确认公式；没有宣称该 checkout 是最新 release |
| EvalScope `/Users/zcw/Desktop/workspace/evalscope` | `0e383e5fd2cf20882d14ac6ad3c8cd4e0a72bd95`，origin 为 `modelscope/evalscope` | 本地 perf 源码确认随机 chat、embedding、rerank 路径 |
| GuideLLM `/Users/zcw/Desktop/workspace/guidellm-main` | 无 `.git` 的源码快照，无法确认 revision | 在线官方 README 可访问；本地 `docs/guides/multimodal/synthetic_vision.md` 对应线上路径返回 404，视觉细节只按本地快照报告 |
| AIPerf `/Users/zcw/Desktop/workspace/aiperf-main` | 无 `.git` 的源码快照，无法确认 revision | 正确官方仓库为 `ai-dynamo/aiperf`；其 YAML 分布及 synthetic 文档在线可访问。`NVIDIA/aiperf` 路径返回 404，未将其当作权威来源 |
| vLLM `/Users/zcw/Desktop/workspace/vllm-main` | 无 `.git` 的源码快照，无法确认 revision | 官方 `latest` serve CLI 文档标明 developer preview；本文不把其等同 stable release |
| SGLang、GenAI-Perf、inference-perf | 本轮通过官方在线资料补充 | 只按取回的文档/README 确认能力，不与本地五仓源码深度混同 |

线上文档核对时间：2026-10-13，Asia/Shanghai。下载目录名中的 `main` 不足以证明内容、提交或版本与上游当前主分支一致。

## 能力矩阵

| 维度 | 我方当前实现 | 对照工具证据 | 实际差距与取舍 |
|---|---|---|---|
| 定长输入 | `string/tokenid`、精确 chat 长度模式 | AISBench 重复字符串/token ID；vLLM decode 后再 encode 校正；GuideLLM Faker 文本截取 token | 基础能力已覆盖。保留单位区别，不把所有模式改名为精确 token |
| 单变量长度分布 | 初探 uniform、gaussian、zipf；本轮加 lognormal，显式 min/max | AIPerf fixed/normal/lognormal/multimodal/empirical；vLLM 输入输出 range ratio | lognormal 已补；通用 mixture/empirical scalar 仍缺；两边 lognormal 参数化不同 |
| 输入输出相关性 | `lengths` 权重抽取完整 turn 组合；profile 抽完整经验会话 | AIPerf ISL/OSL pair 权重及 pair 内标准差 | 我方已有联合结构，不能把 input/output 独立采样误称为保留相关性 |
| 多轮与工具 | random/seed 维护离线历史；profile 保留完整历史与结构；scenario 可传 tools/tool_choice | GuideLLM synthetic text 有 conversation graph 与工具配置；EvalScope RandomMultiTurn | 与 live continuation 区分：离线随机 assistant 历史不是模型未来会生成的真实回答 |
| 前缀共享 | tokenid 单公共前缀；scenario 按 category 和 prefix group 生成；profile 持久化最终拟合文本等价关系 | AISBench 单 prefix；AIPerf prefix pool/trace synthesis；GuideLLM prefix buckets | 我方能覆盖组别；需要解释 sampled prefix IDs 不等于服务端实际 cache-hit tokens |
| 内容真实性 | ordinary ID、种子切片、unigram/bigram profile | AIPerf Shakespeare 切片；GuideLLM Faker；vLLM 有序词表取片 | 性能形状、文本语义、draft-model acceptance 是三个不同目标。随机词表不自动代表业务内容 |
| 随机 embedding | 初探只有执行；本轮已加文本数组生成、input_items、本地长度画像与 input.yaml | EvalScope RandomEmbedding/Batch；vLLM random dataset 可 batch | 生成闭环已补，真实服务验收仍待；生成器采用数组，现有 Normalization 也支持单字符串 |
| 随机 rerank | 初探只有执行；本轮已加 query/documents 生成、各类长度与 input.yaml | EvalScope query/documents；AIPerf SyntheticRankings；vLLM RandomDatasetForReranking | 生成闭环已补，真实服务验收仍待；本地各文本计数不等于服务 pair token 总数 |
| 随机图片/视频 | 离线 dataset generate 尚无图片/视频生成 mode；已有 ServeGen prepared mm-image 接入见协议专题 | GuideLLM 按分辨率/帧数/fps 生成；AIPerf noise/assets 与视频；vLLM random-mm | 应补 synthetic image；先明确实际 wire bytes、缓存复用、vision token unknown，再扩视频 |
| 可复现 | seed、recipe/tokenizer 指纹；profile 等价文本持久化；有界批次 | AIPerf 派生 RNG/固定 seed；GuideLLM iteration seed、媒体版本影响字节；EvalScope per-item seed 并行路径 | 记录 tokenizer、template、内容源/生成器版本；媒体“同 seed”不自动代表跨编码器版本逐字节相同 |
| 负载控制 | 本文没有完成所有 Scheduler 源码验收，不对未核实模式作缺失判定 | vLLM Gamma burstiness 与 linear/exponential ramp；SGLang 速率/并发；GenAI-Perf Perf Analyzer；inference-perf 控制负载 | 正文与负载模型应分别验收：先固定 corpus，再比较 open/closed-loop、ramp/replay 和 drain |

## 我方：哪些能力已经有，哪些语义要保住

### 文本内容与会话结构

`RandomContent.sample()` 从 `ModelTokenizer.ordinary` 抽样。`SeedContent.sample()` 从预先落盘的 seeds 选文本 token 切片。`ProfileContent` 使用分组 unigram/bigram 统计，`unigram_mix` 在 0 与 1 之间，分布缓存上限为 64。它不是用 LLM 保证语义正确或匿名化，而是复制 token 与结构特征。[generation.py:56-116](../../perf_benchmark/corpus/generation.py#L56)

`profile` 模式直接抽 `structures.parquet` 中完整会话；如果设置 `lengths` 则拒绝，因为替换长度会破坏联合结构。非 profile 模式用 weighted alternatives 选一整个 `turns` 列表。因此 input/output、轮数、上下文增长的相关性已有表示方式。[generation.py:199-228](../../perf_benchmark/corpus/generation.py#L199)

### 长度单位与精度

`random/seed/profile` 调用 `fit_input()` 对完整 chat request 校正，然后存 actual input；manifest 标识 `exact_input_lengths: true`、`service_output_lengths: not_run`。这表示所选本地 tokenizer/template 下的精确输入，不表示远端服务实际 usage 或输出达到了目标。[generation.py:269-285](../../perf_benchmark/corpus/generation.py#L269)

`string` 的 input 表示 `A` 重复次数；`tokenid` 的 input 表示采样 ID 数量。后者 decode 后拼公共前缀，再对 chat request 计数。manifest 将单位分别记作 `A_repetitions`、`sampled_token_ids`，并明确 `exact_input_lengths: false`、`actual_input_lengths_verified: true`。既有单位与准确标记应保留。[synthetic.py:86-137](../../perf_benchmark/corpus/synthetic.py#L86)

对于 embedding，需要分别 encode `input` 各项，再汇总；数组项数不是请求数。对于 rerank，生成时可以记录 query/documents 各自本地长度，但服务可能把 query 与每篇文档组装成 pair，并加入 special tokens。仅 `len(encode(query))+sum(len(encode(document)))` 不足以声称模型真实处理 token 总量：vLLM 自己的 rerank sample 会按 batch 中每个 pair 重复 query 贡献并计 separator。服务 usage 可得时仍是正式 token 事实；本地文本计数保持估算口径。[我方 Normalization](../../perf_benchmark/plugins/normalization/rerank/__init__.py#L26)、[vLLM 样本计算](/Users/zcw/Desktop/workspace/vllm-main/vllm/benchmarks/datasets/datasets.py:870)

### 前缀与复现

普通 scenario 的前缀由 seed/category/prefix group 稳定生成；`session_index % groups` 决定组，最多缓存 32 个且仅缓存不超过 4096 个采样 ID 的前缀。profile 模式保存的是**最终拟合后的文本**，后续请求重用它，再验证长度与组合约束。这避免同一随机流 decode 的未修正文本和最终 request 不同。[generation.py:119-138](../../perf_benchmark/corpus/generation.py#L119)、[generation.py:246-273](../../perf_benchmark/corpus/generation.py#L246)

不过 `shared_prefix_tokens` 的现有实现先抽 N 个 IDs，再 decode 并拼接分隔符，它描述生成控制量；当前 source 不足以证明完整 request 在本地重 tokenization 后有恰好 N 个共同前缀，更不足以证明 vLLM/SGLang 命中了 N 个 KV token。对 prefix cache 应比较完整模板后的共同 token 序列、服务缓存统计与 warmup/cycle salt，不能仅显示配置值。

### 本轮非生成类随机负载

新生成器每条数据生成一个 Session/Turn；embedding 的 `input_items` 是一请求中的文本数，rerank 则是 documents 数，query 不计入 input_items。采样单位为 token ID 数，decode 后重新 encode 得到每段实际本地长度；manifest 明确 `exact_input_lengths: false`、`actual_input_lengths_verified: true`、`service_input_tokens: not_run`。这些字段避免把随机 ID 个数说成实际文本 tokens。[text_workloads.py:45-84](../../perf_benchmark/corpus/text_workloads.py#L45)

`profile/lengths.parquet` 记录 Session、input_items、text_tokens 与本地汇总 input_tokens；DuckDB 汇总 min/mean/max/p50/p95。context 限制按每项 embedding 文本、或 query+每篇 document 检查，不把整个 batch 汇总与单模型序列上限混同。manifest 仍注明 service special tokens、rerank query repetition 未计入，正式结果仍以服务 usage 为准。[text_workloads.py:53-87](../../perf_benchmark/corpus/text_workloads.py#L53)

### 分布的具体公式

`length_sampler()` 支持：

- 整数固定长度，允许 1 至 1,048,576。
- `uniform`：`rng.uniform(min,max)` 后转 int；当 min<max 时，整数 max 通常不会采到。不是包含上下界的均匀整数采样。
- `gaussian`：`rng.normal(mean,sqrt(variance))`，然后 clip 到 min/max，再转 int。variance 不是 stdev；clip 不是拒绝采样。
- `zipf`：`rng.zipf(alpha)`，`1<alpha<=10`，再 clip。min 较大时会把大量质量压到下界，不是区间内重新归一化的 Zipf。
- 本轮新增 `lognormal`：`rng.lognormal(mean,sigma)` 后 clip，再转 int；`sigma>=0`，mean/sigma 必须有限。mean 是 `ln(X)` 所服从正态分布的均值，sigma 是该正态分布标准差，因此未 clip 时原始长度期望为 `exp(mean+sigma²/2)`。不能把 AIPerf 的原始长度 mean/median 直接填进来。

原有三种语义与所核实的 AISBench 公式一致，lognormal 则直接采用已有 NumPy 参数。该公共采样器供 string 输入/输出、tokenid 输出，以及新 embedding/rerank 长度使用；tokenid 输入仍是现有固定 ID 数。新增别的工具风格不能悄悄改现有 distribution 同名参数含义。[synthetic.py:32-66](../../perf_benchmark/corpus/synthetic.py#L32)、[AISBench synthetic.py:174-188](/Users/zcw/Desktop/workspace/benchmark/ais_bench/benchmark/datasets/synthetic.py:174)

## 各工具的具体做法

### AISBench

本地 `SyntheticDataset` 的 string 配置只允许 uniform/gaussian/zipf；参数命名为 `MinValue/MaxValue`、`Mean/Var`、`Alpha`。公式分别是连续 uniform、normal 的 `sqrt(Var)`、Zipf，然后 clamp/truncate。tokenid 模式从去掉 special IDs 的词表取样；公共 prefix decode 一次，再拼每个独立正文的 decode。源码并没有在这一 load 分支重新 encode 最终字符串，因此 sampled IDs 数不应理解为最终请求 tokens。能力适合快速造形状，准确 token 验收需要额外一步。[公式](/Users/zcw/Desktop/workspace/benchmark/ais_bench/benchmark/datasets/synthetic.py:174)、[tokenid](/Users/zcw/Desktop/workspace/benchmark/ais_bench/benchmark/datasets/synthetic.py:328)

### EvalScope

本地 perf 数据集插件已有随机 embedding、batch embedding、rerank、多轮与视觉生成。`RandomEmbeddingDatasetPlugin` 在上下界之间做包含 max 的整数抽样，再调用 `gen_prompt_decode_to_target_len`，不应用 chat template。rerank 默认 10 documents，文档长度默认是 query 的 5 倍，`extra_args` 可改变数量和比例；query 长度独立抽取，documents 使用该 query 长度的比例。[embedding_dataset.py:21-66](/Users/zcw/Desktop/workspace/evalscope/evalscope/perf/plugin/datasets/embedding_dataset.py:21)、[rerank_dataset.py:105-167](/Users/zcw/Desktop/workspace/evalscope/evalscope/perf/plugin/datasets/rerank_dataset.py:105)

随机 chat 生成路径对 tokenizer 使用完整词表 `len(tokenizer)`，除了 special IDs 还排除 byte-fallback token，注释明确指出独立 UTF-8 byte decode/reencode 会造成 token 膨胀。并行生成通过 per-item seed 与 generation plan 固定顺序，worker 只负责转换；这是应参考的可复现设计，而不是按 worker 数改变 RNG 分流。[random_dataset.py:27-138](/Users/zcw/Desktop/workspace/evalscope/evalscope/perf/plugin/datasets/random_dataset.py:27)、[过滤](/Users/zcw/Desktop/workspace/evalscope/evalscope/perf/plugin/datasets/random_dataset.py:167)

### AIPerf

在线官方 YAML 文档支持 fixed、normal、lognormal、multimodal、empirical；normal 使用 mean/stddev，lognormal 使用 mean/median，mixture 的每个 peak 自身也是一种分布，empirical 从明确 value/weight 取离散值。上下界采用 clamp；它会在边界堆积概率，不是 truncated distribution。适用字段不止文本长度，还包括轮数、turn delay、图像尺寸、音频长度和 rankings passages。[官方分布文档](https://raw.githubusercontent.com/ai-dynamo/aiperf/main/docs/tutorials/yaml-distributions.md)

本地 `SequenceLengthDistribution` 先按累计权重选择 ISL/OSL pair，再在 pair 内按可选标准差采样，效率为 O(log n)。`SyntheticRankingsDatasetComposer` 单请求生成 query 与多个 passages，为 query、passages、passage count 派生独立 RNG。值得注意的是该 composer 当前提取 expected_value 与 normal stddev，并调用 positive-normal sampling；不能仅因为配置层允许 lognormal/empirical，就认定 rankings composer 已端到端消费所有五种分布。[sequence_distribution.py:132-199](/Users/zcw/Desktop/workspace/aiperf-main/src/aiperf/common/models/sequence_distribution.py:132)、[synthetic_rankings.py:19-108](/Users/zcw/Desktop/workspace/aiperf-main/src/aiperf/dataset/composer/synthetic_rankings.py:19)

官方 synthetic 文档描述文本来自预 tokenize Shakespeare 切片；图片支持 noise、assets 与目录，noise 几乎不可压缩，同分辨率的 wire size 可能远大于自然图片。因此 benchmark 不能只控制分辨率而忽略媒体字节、缓存复用与 content mode。[官方 synthetic 文档](https://raw.githubusercontent.com/ai-dynamo/aiperf/main/docs/tutorials/synthetic-dataset.md)

### GuideLLM

本地 synthetic text 的 `_create_prompt()` 用 Faker 文本扩到足够长，encode 后截到目标长度，再 decode 且跳过 special tokens。这里的“目标 token 数”属于生成步骤，截取后 decode 的最终字符串和完整 chat template 仍可能改变实际输入。prefix buckets 和 conversation graph 为复杂多轮/共享提供了数据模型，但不应直接复制其 schema 到我方。[synthetic.py:452-470](/Users/zcw/Desktop/workspace/guidellm-main/src/guidellm/data/deserializers/synthetic.py:452)

本地视觉文档明确提供 images_per_request、width/height/resolution、gradient/noise/solid/checkerboard；视频指定 frames/fps/bitrate。gradient 用于近似自然媒体压缩，noise 用于最坏 wire size，逐行 seed 让媒体字节不同以绕开预处理缓存。文档也明确相同 seed 的 MP4 字节依赖 ffmpeg/PIL 版本。这些细节在本地快照可核实，对应在线视觉文档未取回，不能声称已验证当前上游版本。[本地视觉指南:9-95](/Users/zcw/Desktop/workspace/guidellm-main/docs/guides/multimodal/synthetic_vision.md:9)、[视频生成入口:41-88](/Users/zcw/Desktop/workspace/guidellm-main/src/guidellm/data/deserializers/synthetic_video.py:41)

### vLLM 与 SGLang

本地 vLLM `RandomDataset` 不是逐 token 独立均匀抽样正文：它按随机 offset 和请求 index 在 allowed_tokens 中选连续序列，再 decode/reencode 校正。`get_prefix()` 也先校正前缀，仍然可能产生 mismatch 并报告。正文用校正后的 token 数记录 prompt_len；embedding 支持 batch，rerank 专门按 pair 计算 query 的重复贡献。[datasets.py:629-770](/Users/zcw/Desktop/workspace/vllm-main/vllm/benchmarks/datasets/datasets.py:629)、[rerank:778-885](/Users/zcw/Desktop/workspace/vllm-main/vllm/benchmarks/datasets/datasets.py:778)

在线 vLLM serve 的 prefix 长度与随机 context 相加，context 按 input_len×(1±range_ratio) 抽样。random-mm 额外控制媒体个数和其 range ratio。负载到达可用 Gamma interarrival：shape=burstiness，scale=1/(rate×burstiness)，1 为 Poisson，低于 1 更突发，高于 1 更均匀；另有 linear/exponential ramp。默认无穷 rate 与有限 rate 的负载含义不同。[官方 CLI 文档](https://docs.vllm.ai/en/latest/cli/bench/serve.html)、[本地负载实现:368-504](/Users/zcw/Desktop/workspace/vllm-main/vllm/benchmarks/serve.py:368)

SGLang 官方 bench_serving 提供 random 与真实数据集、image-count/resolution，streaming/nonstreaming、request-rate 与 max-concurrency。它也报告 retokenized 输出数。因此本项目优先补齐 vLLM/SGLang OpenAI-compatible 数据与请求路径合理；原生 `/generate` 的支持应由 Executor 专题单列，不为随机生成增加服务专用判断。[官方 bench_serving](https://docs.sglang.ai/developer_guide/bench_serving.html)

## 其他成熟工具：为什么值得纳入，不能怎样误用

GenAI-Perf 区分 num-dataset-entries、request-count、warmup-request-count，合成长度用 mean/stddev，prefix pool 与输出长度为独立控制。它依赖 Perf Analyzer 的请求率/并发负载，官方还给出 Dynamo 正弦变化请求率的 payload 生成示例。值得借鉴的是把数据唯一性、重复消费、warmup 和 offered load 分开；有限数据集无限 cycle 会改变 prefix/cache 环境。[官方文档](https://docs.nvidia.com/deeplearning/triton-inference-server/user-guide/docs/perf_analyzer/genai-perf/README.html)

inference-perf 为 Kubernetes 推理场景提供可配置负载和数据生成。其官方 README 已取回，本文没有逐类核实它的所有 sampler/负载模式，故只作为后续围绕真实部署和外部服务指标的对照候选，不照搬其他工具 README 的横向能力矩阵。[官方 README](https://raw.githubusercontent.com/kubernetes-sigs/inference-perf/main/README.md)

## 补齐设计与验收

| 顺序 | 补齐项 | 最简单完整责任边界 | 必须验证 |
|---|---|---|---|
| P0，本轮已补生成 | 随机 embedding/rerank | 已新增对应输出形状与 Normalization input.yaml，复用 tokenizer、采样、缓存和 RowsWriter；没有追加 Stage | 生成与本地验证见总报告；真实 OpenAI-compatible endpoint → SQLite/报告仍需服务前置条件，不能以本地通过代替 |
| P1 | synthetic image | 离线生成固定尺寸/数量与可控复用的图片数据；复用已有媒体 Normalization/BlobStore 路径 | 实际发送 bytes/MIME、图像尺寸与数量、唯一/复用模式、vision input tokens 的 unknown/usage、真实 VL 服务；生成不得进入测量热路径 |
| P1，部分已补 | 分布增补 | lognormal 已复用 NumPy 补入现有采样器；empirical scalar/mixture 仍未补，已有 weighted turns/profile 继续表示联合会话 | lognormal 参数与 clip/truncate 本地验证见总报告；跨工具配置必须先转换参数化 |
| P2 | prefix 精度验收 | 在现有画像/compare 中显示模板后共同前缀 token 与文本分组；cache 命中属于服务观察 | decode/reencode 变化、完整模板、prefix_groups、warmup/cycle salt、vLLM/SGLang 服务 cache 指标；不能由文本相等直接宣称 KV hit |
| P2 | synthetic video | 图片路径跑通后复用公共媒体输送，选择成熟受维护编码器 | frames/fps/duration/bytes、编码器版本、实际 video_url/帧路径、服务支持矩阵；不得把帧数等价成 video token |
| P2 | 负载模型对照 | 固定同一 corpus 后再核实现有 Scheduler 对 Gamma/ramp/replay/think-time 的覆盖；通用时钟/队列复用 scheduling | offered/admitted/completed、到达偏差、stop/drain、队列满与负载不足；客户端开销/尾延迟同条件测量 |

本专题研究没有运行远端模型。本轮生成器与 lognormal 源码补齐已核实，其验证结果由总报告记录；上表其余项目仍是验收要求与后续优先级。不能用本地 normalization tests 或 mock HTTP 的通过，宣称真实 vLLM/SGLang compatibility/容量验收完成。

## TypeSafe：应放在语义判断，不能放在数据真值

本次读取 TypeSafe 的 live index、构建指南及 pre-parsed value extraction cookbook。其模式是代码先产生候选，模型对候选作窄的类型化判断，代码保有执行控制。[构建指南](https://docs.typesafe.ai/concepts/how-to-build-with-system-one.md)、[候选选择 cookbook](https://docs.typesafe.ai/cookbooks/pre_parsed_value_extraction_cookbook.md)

适合本项目的一项机会是**离线陌生数据集 schema 建议**：代码列出 Arrow 字段、有限样例、已登记 Normalization 候选；TypeSafe Choice 选择 chat/embedding/rerank/image/video 或 no-match，再选择字段候选。输出成为待审阅的 normalization 配置，仍由严格 settings parser 与契约校验。这样可减少基于字段名或自然语言意图的脆弱猜测；不要让判断修改用户数据、自动产生新的未知字段，或静默 fallback。

另一项机会是**业务内容分组**：给源文本打可复用类别或语义有效性标记，落到离线 metadata，再以确定性 Selector 使用。标记是模型判断，不是 measured fact；低置信/no-match 不得转成伪造 token/usage 或删掉失败样本。

tokenization、随机数、长度公式、prefix equality、query/document 计数、协议 JSON/SSE framing、timing 与正式统计全部保持确定性。调用 TypeSafe 会产生外部时延与成本，不进入 Request prepare/execute 的计时或热路径；本轮不因为 skill 可用就新增运行时 SDK 或 AI 依赖。
