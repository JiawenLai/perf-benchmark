# 离线负载

`perf-benchmark dataset inspect` 只读检查 Loader schema 和最多 32 行的字段空值情况；配置同时包含
Normalization 与 Selector 时，还会完整准备一次离线数据并报告 source、候选、选中 Session/Turn
数量以及输入、目标输出长度和时间覆盖分布。它仅给字段候选与时间单位疑点，不输出正文样本，
也不自动生成正式字段映射。可直接传入 Run YAML 或包含 `loader`、`normalization`、`selector`
的独立 YAML。仓内 schema 示例：`uv run perf-benchmark dataset inspect examples/dataset-inspect.yaml`；
已有完整 Run 配置可用于选前选后审计，但须保证其中引用的本地数据和 tokenizer 可用。

`perf-benchmark dataset stats` 分析本地 Chat 来源，`dataset generate` 从 random、seed、profile、string、tokenid、embedding 或 rerank
模式生成请求，`dataset compare` 对比离线画像及服务结果。这三条命令的配置和样例在
[`examples/corpus/`](../examples/corpus/)；发布采用临时目录与原子 rename，产出 Parquet、画像和
manifest，不写入 Run 的 SQLite。

`dataset generate` 的全部模式使用默认系统缓存目录
`perf-benchmark/corpus/v1`（由 `platformdirs` 定位）。缓存键包含完整生成配置、tokenizer
内容指纹与绝对路径，以及 seed/profile 来源文件的路径、大小和修改时间。首次生成完成并通过离线画像
分析后才发布缓存；相同输入再次执行直接复用完整的 Parquet、画像和 manifest，也可复制到
另一个 `--output`。若配置或来源变化，会生成新缓存并替换原 `--output`；旧缓存保留，可供
旧配置复用。若缓存文件缺失或内容损坏，会重新生成。输出目录中的
`.generation-cache.yaml` 记录缓存键与文件校验值，不属于 Run 结果。缓存命中仍需读取
tokenizer 并校验文件，因此不会完全消除准备耗时。请不要修改已发布的生成包；修改后重跑
会从缓存恢复。
CLI 返回值中的 `cache_hit` 表示本次是否跳过了生成和画像分析；它不写入生成包 manifest。
tokenid manifest 增加顺序采样命中比例后，生成缓存版本已更新。下次用相同配置生成时会重新计算，
不会把缺少这些字段的旧缓存当成当前结果。生成缓存版本仍是 4。`tokenize_prompt` 属于配方，
会进入缓存键；未设置该字段的文本 tokenid 配方键不变。带 `tokenize_prompt: true` 的包是
completions 整数 prompt，不能把旧的文本包当成 exactness 包，也不能反过来读。

Chat 生成配置可以带 `dataset.tool_content: send | text`，默认 `send`。`send` 不改变请求、
`input_tokens` 或 manifest。`text` 在精确长度拟合之后把工具调用改写成普通文本再写入
Parquet：丢掉 `tools` / `tool_choice` / `parallel_tool_calls`，不把 schema 写入 prompt；
格式与 Run 配置相同，见用户指南。写出的 `input_tokens` 按转换后的消息重算。manifest 仅在
`text` 时增加 `tool_content`，包含转换过的 tool_call / tool_result 数量，以及相对 `send`
的输入 token 差值。这两种生成包的请求内容不同，不能当作同一负载比较。embedding、rerank、
string 和 tokenid 模式不接受 `text`。

首次合成采用有界批处理、fast tokenizer 批量解码/计数和公共前缀复用；相同 string
长度的模板 token 数会在本次生成内缓存。算法依据、工作量边界和实测结果见
[Corpus 生成性能](corpus-generation-performance.md)。

`mode: embedding` 生成字符串数组 `input`，`input_items` 指定每请求输入数量（默认 1），
`input` 指定每条文本的采样 ID 数。`mode: rerank` 生成 `query` 和 `documents`，
`input_items` 指定文档数，`query_tokens` / `document_tokens` 分别指定采样 ID 数。
长度均接受整数或下文的 uniform/gaussian/zipf/lognormal 分布；示例为
[`embedding.yaml`](../examples/corpus/embedding.yaml) 和 [`rerank.yaml`](../examples/corpus/rerank.yaml)。
生成包的 `input.yaml` 自动选择对应 Normalization，分别配对 `openai-embeddings` 和 `rerank` Executor。
它记录本地 tokenizer 的绝对路径；把生成包移到其他机器时须将该路径改为目标机器的相同 tokenizer。
这两种模式不接受生成用的 `output_tokens`、`output_policy` 或 Chat template 配置。

文本不套 Chat template；解码后重新 encode，`input_tokens` 是各文本本地计数之和，
Rerank 的 query 只计一次。它是输入画像估算，不包含服务 special tokens，也不声称等于
Rerank 后端对每个 query/document 对的实际工作量。上下文检查分别按每条 embedding 输入、
每个 query/document 对的本地计数执行，最终 token 事实仍以服务 usage 为准。
首次生成按原有 query/document 顺序采样，保留模型自身的解码后处理，再批量重新计数；
每批最多 128 条文本，累计采样达到 65,536 个 ID 后停止收集，最后一条文本可超过该预算。
批次可跨请求或在同一请求内拆分，不改变 seed 对应的正文、请求顺序和实际 token 数。
该预算限制工作量，不是字节内存上限；完整单个请求仍须容纳其全部输入文本。
正确性边界及首次生成的速度、内存对照见[首次文本生成验证](text-generation-performance-2026-10-19.md)。
`profile/lengths.parquet` 保存逐请求和逐文本计数，`profile.yaml` 保存分布汇总；
它不是用于 Chat 的 unigram/bigram 画像，不能作为 `mode: profile` 的来源。
这两种模式只有请求延迟、成功率和输入画像，不生成输出 token 目标或伪造生成时间指标。

`mode: string` 和 `mode: tokenid` 对齐本地 AISBench `SyntheticDataset` 的合成能力，
每个 Session 生成一个 user 请求，两种模式均支持缓存与固定 seed：

| AISBench 配置 | 本工具配置 | 含义 |
| --- | --- | --- |
| Type | mode: string / tokenid | 合成方式 |
| RequestCount | sessions | 单轮请求数量 |
| TokenIdConfig.RequestSize | input（整数） | 解码前采样 ID 总数 |
| TokenIdConfig.PrefixLen | shared_prefix_tokens | 每个前缀组共用的采样 ID 数量，默认 0 |
| — | shared_prefix_ratio | 公共前缀占 input 的比例，接受 0–1 数值或百分比字符串，按十进制比例向下取整 |
| — | prefix_groups | 不同公共前缀的个数，默认 1；按 `session_index % prefix_groups` 分配。等同 EvalScope `--prefix-count`，不是实测命中率 1/N |
| — | target_prefix_hit_rate | 本工具的顺序冷启动模型，按理论命中比例反推最近的整数 PrefixLen |
| — | block_size | 服务 prefix cache 的 block 大小（token）。设置后 PrefixLen 只取它的整数倍 |
| — | dp_size | 单入口内独立缓存的 DP rank 数。每个前缀组在每个 rank 上的第一条请求按冷请求计；省略时为 1 |
| StringConfig.Input | input（整数或分布对象） | 以空格分隔的 A 的重复次数 |
| StringConfig.Output / 模型输出上限 | output_tokens（整数或分布对象） | 每个请求的输出 token 目标 |

分布对象使用 `method`、`min`、`max`；`gaussian` 还需 `mean`、`variance`，`zipf` 还需
`alpha`，`lognormal` 还需 `mean`、`sigma`（底层正态分布的均值和标准差，非最终 token 长度均值）。
`lognormal` 按 NumPy `Generator.lognormal` 采样后截到上下界再取整，`sigma` 必须非负。
它用于长尾文本/输出目标长度。uniform 按连续均匀分布采样后取整（上下界相等时固定，其他情况上界不包含）；
gaussian 用方差平方根作标准差；gaussian/zipf 先截到上下界再取整。这与 AISBench 源码
算法一致，随机数流不保证与它逐条相同。输入、输出可独立选择分布。

`tokenid` 先解码一次每个前缀组的公共前缀，每个请求独立采样并解码剩余 ID 后直接拼接。
组 0 仍使用请求随机流，因此 `prefix_groups: 1` 与省略该字段的采样顺序相同；其余组使用
独立种子，不改变请求尾部的随机流。`shared_prefix_tokens` 可从 0 到 input。
`string` 生成重复的 A 文本，不接受前缀字段。

`shared_prefix_tokens` 和 `shared_prefix_ratio` 二选一，同时配置即报错；它们也不能与
`target_prefix_hit_rate` 混用。省略全部控制时保持 0 个公共前缀 token。比例只用于固定长度的
`tokenid` 配方，适用于原始 token IDs 和解码文本两种交付方式。例如：

```yaml
input: 10000
shared_prefix_ratio: 0.9  # 或 "90%"；等价于只设置 shared_prefix_tokens: 9000
```

前缀长度为 `floor(input × ratio)`，剩余长度生成随机尾部，不进行冷启动补偿。
取整使用十进制数值，避免浮点误差把 `100 × 0.29` 算成 28 个 token。0 / `"0%"` 表示无公共前缀，
1 / `"100%"` 表示整条输入来自前缀池。布尔值、非有限数、越界比例和不带百分号的字符串均拒绝。
manifest 的 `requested_shared_prefix_ratio` 保存归一化后的请求比例，`shared_prefix_tokens` 保存实际整数长度；
其余生成与缓存流程不变。相同 seed 下，比例配方与等价的显式 token 数配方生成相同正文。
完整示例为 [prefix-ratio.yaml](../examples/corpus/prefix-ratio.yaml)。该比例描述输入结构，不保证服务端缓存命中率。

`prefix_groups`（EvalScope `--prefix-count`）只决定池子里有几段公共前缀。N 必须是 1 到
sessions 的整数；每段长度是 `shared_prefix_tokens`，第 i 条 session 用第 `i % N` 段。
任意一段连续构造、长度不少于 N 的区间里，各前缀出现次数相差不超过 1。改 N 不改变每条请求的
input 长度上界。N 个前缀不是实测缓存命中率 1/N：容量、驱逐和调度都会改变命中。这和
EvalScope 的池子平衡，以及下文理论比例与实测的分开，是同一条诚实边界。

`tokenize_prompt: true` 是 opt-in，对应 SGLang
[#40900](https://github.com/sgl-project/sglang/pull/40900) 的 `--tokenize-prompt` 和
EvalScope stress-test 的 `--tokenize-prompt`
（[示例](https://evalscope.readthedocs.io/en/latest/user_guides/stress_test/examples.html)）。
基准是 tip `d74069e588ed51634e4a2c0d78f32702b2eeb4ef`。它只加在 `mode: tokenid` 上，并且只生成单轮。
`multi_turn: true` 或配方里的 `turns` 会直接失败。未设置或 `false` 时仍走下面的文本 tokenid，
不改变 `examples/corpus/tokenid.yaml`。

这条路径把每条请求写成原始 token ID：公共前缀 ID（长度 `shared_prefix_tokens`）后面接该请求自己的
后缀 ID，总长度等于整数 `input`。它不解码、不套 chat template、也不重新 encode。
Parquet 的 `prompt` 是整数数组。manifest 写 `delivery: tokenize-prompt`、
`validation.exact_input_lengths: true`，并保留 tokenizer / recipe 指纹、`shared_prefix_tokens`
和 `prefix_groups`。它不写 chat unigram/bigram 画像，避免把这些 ID 再编成文本。
`input.yaml` 绑定 Normalization `tokenize-prompt`。
Run 必须用 `openai-completions` 把 `prompt: [<int>, …]` 发到 `/v1/completions`，让服务端跳过文本再分词。
`openai-chat` 会套模板，不能当作这条 exactness 路径。
`cache_isolation: none` 可用于普通共享前缀回放，允许跨 Trial 共享缓存。
`cache_isolation: salt` 发送顶层字段，整数 prompt 保持原样，同一 Trial/cycle 内可共享前缀。
`first_turn_prefix` 要求文本，遇到整数数组 prompt 会失败。
示例是 [tokenid-tokenize-prompt.yaml](../examples/corpus/tokenid-tokenize-prompt.yaml) 和
[run-tokenize-prompt.yaml](../examples/corpus/run-tokenize-prompt.yaml)。

主动缓存预热可以直接读取这类产物。使用
[`cache-warmup-token-prefix.yaml`](../examples/corpus/cache-warmup-token-prefix.yaml)，设置
`application.preparation.cache_warmup.source: token_prefix`，手工填写 `tokens` 与
`max_requests`。已有 manifest 的 `shared_prefix_tokens` 可作为 K 的配置依据。
运行时从 Selector 后的初始范围读取实际 prompt，按截取的原始 ID 序列去重，超过不同前缀数上限会
在发送前失败。现有 Parquet 和 manifest 格式保持原样。完整首轮预热另见
[`cache-warmup-first-turns.yaml`](../examples/corpus/cache-warmup-first-turns.yaml)。

预热与正式请求只使用同一个 `pipeline.executor.settings.base_url`。`repeats` 按每个实际前缀连续
展开副本：四个前缀、`repeats: 2` 得到 A,A,B,B,C,C,D,D；`concurrency` 独立控制预热在途数（1–32），
不绑定 DP 数，不发送 rank 路由指令。示例设预热并发 8，正式并发独立设置。已有的
[Chat 前缀池示例](../examples/corpus/cache-warmup-dataset.yaml)也可以直接读独立输入，并使用同样的重复策略。
这保留输入池和副本数量；服务端路由与 KV 容量决定实际命中，较高并发的提速必须另做实机对照。

`target_prefix_hit_rate` 取 0 到 1 的有限数，用来选择整数 PrefixLen，不能和
`shared_prefix_tokens` 或 `shared_prefix_ratio` 同时设置。顺序发送、每组第一条为冷请求、其后请求复用该组全部
采样前缀时，采样 ID 命中比例为：

```text
(sessions - prefix_groups) * shared_prefix_tokens / (sessions * input)
```

目标高于 `(sessions - prefix_groups) / sessions` 时失败，因为即使前缀等于整段 input
也达不到。选中的整数是最接近目标的 PrefixLen；manifest 同时写出请求的目标、该整数、
命中 token 数、查询 token 数和由整数重算的 `theoretical_prefix_hit_rate`。平局按
Python `round` 的偶数规则。未设置 `block_size` 和 `dp_size` 时，这个比例只描述采样 ID
的生成控制，不包含 chat template、decode 后再 encode 的长度变化、block 对齐、并发重叠
或数据并行。它不是服务 KV cache 命中率。服务若在 usage 中返回缓存 token，正式结果里
已有的 `token_cache_token_hit_rate` 才是实测；两者不要混成同一个数。

`block_size` 和 `dp_size` 只在 `tokenid` 下生效，用来把上面的反算对齐到服务 block，
并计入多 DP 冷启动。省略两者时，manifest 字段和 PrefixLen 与仅有 `target_prefix_hit_rate`
的结果相同。设置其中任一字段后：

- 每个前缀组的请求按出现顺序轮转到 `dp_size` 个独立缓存。组内第 `k` 条（从 0 计）在
  `k < dp_size` 时是冷请求。`dp_size: 1` 时热请求数仍是 `sessions - prefix_groups`。
- 命中 token 数为 `热请求数 * PrefixLen`，分母仍是 `sessions * input`。
- `block_size` 要求显式 `shared_prefix_tokens` 或比例计算出的 token 数是它的整数倍；比例不自动对齐，
  不能整除时直接报错。目标命中率只在
  `0, block_size, 2 * block_size, ...` 里选择，上限是不超过 input 的最大倍数。
  平局仍按 Python `round` 把「连续 PrefixLen / block_size」取到偶数个 block。
- 目标高于该上限时失败，即使不加 block 对齐时还能达到。
- manifest 额外写出 `block_size`（仅当设置了它）、`dp_size`、`effective_target_hit_rate`
  （有目标时等于对齐后的理论比例；显式 PrefixLen 时为空）、`reachable_prefix_hit_rate_min`
  （0）和 `reachable_prefix_hit_rate_max`。这一档的 effective 与 theoretical 相同，因为
  每条热请求命中同一段对齐前缀。

这条扩展仍然不包含 chat template、decode 后再 encode、并发重叠，也不给请求打上
DP rank，也不发送 `X-data-parallel-rank`。它描述的是「顺序发送、并发为 1、每个组的请求
按出现顺序落到独立 rank 缓存」时的采样 ID 比例。服务若不是这种路由，理论比例不会变成
实测命中率。

主动缓存预热会改变初始条件。开启后，manifest 的 `theoretical_prefix_hit_rate` 所依赖的每组、
每 rank 首次请求冷启动假设不适用于该 Run。该值仍保留生成时的含义。查看正式 Run 的 usage 或
正式窗口 Prometheus 计数时，分别使用对应的实测口径。准备摘要记录客户端发送事实与初始 cycle
范围，后端命中、驻留和 rank 覆盖需要另行验证。

可选核对使用两份已经保存的 Prometheus 文本，而不是在生成或 CI 里访问 Prometheus。
`perf_benchmark.corpus.prefix_cache.prefix_cache_counter_delta(baseline, after)` 对
vLLM 的 `vllm:prefix_cache_queries` / `vllm:prefix_cache_hits`（含 `_total` 后缀）做
token counter 差分。使用 `prometheus-client` 的标准文本解析器处理标签和转义；带
`engine` 标签时按 rank 分开，并给出全局比值。旧的 `vllm:gpu_prefix_cache_queries` /
`vllm:gpu_prefix_cache_hits` 计量单位是 block，直接拒绝，不转换成 token 数，也不能和
当前指标混用。counter 回退、两份快照的序列不一致，或命中增加而查询没有增加时失败。
这个比值来自服务的 token 计数，可以和 manifest 的 `theoretical_prefix_hit_rate`
并列查看，但分母可能不同，不能写回生成比例。带时间戳的采样由
`prefix_cache_counter_window(samples, measured_start)` 取测量窗口开始前的最后一次采样作基线，
结果等于该窗口的 token 差分，开始前没有采样则失败而不是记 0，对齐
[agentx-harness#57](https://github.com/SemiAnalysisAI/agentx-harness/pull/57)
`0ba8193fa812a3348a3b220232be9f6e6f3c4836`。

普通 Run 可通过 `application.prefix_cache` 启用 vLLM Prometheus 观测。填写要采集的服务或 Pod
的 `/metrics` URL。一个端点可以同时暴露多个 DP rank。PD 分离部署可填写各 prefill 实例的地址，
覆盖分母以配置的端点数量为准。

```yaml
application:
  prefix_cache:
    targets:
      - {name: prefill-0, url: 'http://127.0.0.1:8000/metrics'}
      - {name: prefill-1, url: 'http://127.0.0.1:8001/metrics'}
    timeout_seconds: 5
```

`targets` 至少包含一项，名称和 URL 分别唯一。填写绝对 HTTP(S) URL，省略凭据、查询参数和片段。
每个端点每次抓取的超时默认为 5 秒，抓取请求独立于 Executor 的鉴权配置。
同一端点的前后两次抓取应指向同一个计数源。对按请求切换副本的负载均衡入口，填写各副本自己的指标地址。

每个 Trial 在正式流量开始前抓取基线，在正式请求收尾后再次抓取。同一端点的一次响应同时提供
queries 和 hits。配置了准备时，基线在服务预热、可选的主动缓存预热及准备 runtime 关闭后抓取。
准备流量的计数已经包含在基线中，正式差分从此开始。
省略 `application.prefix_cache` 时，独占 vLLM 准备仍从 Executor 对应服务的 `/metrics` 采集。
该准备方式要求 `application.preparation.adapter: vllm`、`exclusive: true`，以及 Executor 的
`cache_isolation: salt` 或 `first_turn_prefix`。见[实验、质量关联与交互入口](experiments-and-control.md)。

差分按完整标签集核对前后序列，明细按端点、`model_name` 和 `engine` 显示查询 token、命中 token
和命中率。本地缓存使用 `vllm:prefix_cache_queries_total` 和 `vllm:prefix_cache_hits_total`。
KV Connector 使用 `vllm:external_prefix_cache_queries_total` 和 `vllm:external_prefix_cache_hits_total`，
单独记录明细和覆盖。观测目标覆盖以对应指标族有有效差分的端点数计，包含查询增量为 0 的端点。
端点覆盖反映采集成功情况，缓存是否预热到各个 rank 需要服务侧证据。

本地缓存覆盖全部配置端点时，Trial overall 的 `prefix_cache_query_tokens` 和
`prefix_cache_hit_tokens` 汇总各端点的本地 token 增量。`prefix_cache_hit_rate` 用总命中 token
除以总查询 token。查询增量为 0 时，计数保留 0，命中率标记 `prefix_cache_zero_queries`。
本地覆盖不全时，overall 标量不可用，诊断仍保留有效端点的明细。部分成功的原因码为
`prefix_cache_partial_target_coverage`。KV Connector 的采集覆盖独立于本地缓存。

标量通过 `GET /api/runs/{id}/metrics` 读取，其他窗口的原因码为 `prefix_cache_overall_window_only`。
端点明细保存在 SQLite 和 Parquet 汇总中，通过 `GET /api/runs/{id}/evidence` 的 `trials[].prefix_cache`
读取，也可在工作台的测试信息中查看。明细和可用标量的来源为 `vllm_prometheus`。

端点 HTTP 失败、计数器缺失、序列变化、计数回退等情况都有不可用原因。常见原因包括
`prefix_cache_endpoint_missing`、`prefix_cache_metrics_http_failed`、`prefix_cache_parse_failed`、
`prefix_cache_counters_missing`、`prefix_cache_legacy_block_counters`、`prefix_cache_series_mismatch`、
`prefix_cache_counter_reset` 和 `prefix_cache_hits_without_queries`。缺少正式窗口起点时记录
`measurement_window_unavailable`，缺少对应快照时记录 `prefix_cache_baseline_missing` 或
`prefix_cache_window_sample_missing`。采集失败只影响观测结果。
未开启端点观测且未启用独占 vLLM 准备时，overall 标量的原因码为 `prefix_cache_not_configured`。

Prometheus 计数包含服务在两次采样之间处理的流量。共享服务的其他请求也可能计入。
请求 usage 的 `token_cache_*` 和 `total_cached_tokens` 基于该 Run 的请求响应，manifest 的
`theoretical_prefix_hit_rate` 是生成数据时由整数 PrefixLen 重算的采样比例。三者的分母和采样边界不同。

未设置 `tokenize_prompt` 时，两种模式都重新计算完整 chat template 的实际 token 数并写入数据集，
不把原始采样长度当成实际输入长度；实际输入加输出目标超过 context_tokens 时失败。其 manifest 明确
记录 input_length_unit，exact_input_lengths=false。`tokenize_prompt: true` 的包不经过这步重算，
wire prompt 的 ID 个数就是 input，exact_input_lengths=true。原有 random 模式继续按完整模板
精确定长，并仍用 scenario 的 `shared_prefix_tokens` 与 `prefix_groups` 做精确长度前缀；
那条路径不读取 `target_prefix_hit_rate`。实际服务端输出长度和前缀缓存命中仍需服务端事实验证。

可执行示例为 [string.yaml](../examples/corpus/string.yaml)、
[tokenid.yaml](../examples/corpus/tokenid.yaml)、
[prefix-hit-rate.yaml](../examples/corpus/prefix-hit-rate.yaml) 和带 `block_size` 的
[prefix-hit-rate-blocks.yaml](../examples/corpus/prefix-hit-rate-blocks.yaml)。
精确 token ID 前缀另见 [tokenid-tokenize-prompt.yaml](../examples/corpus/tokenid-tokenize-prompt.yaml)。
生成后，文本包用 [run-prefix.yaml](../examples/corpus/run-prefix.yaml) 走 `openai-chat`；
tokenize-prompt 包用 [run-tokenize-prompt.yaml](../examples/corpus/run-tokenize-prompt.yaml)
走 `openai-completions`。`stop.session_count` 要等于生成的 `sessions`，`cache_isolation` 保持
`none`，`max_concurrency: 1` 才符合上面的顺序假设：

```bash
uv run perf-benchmark dataset generate examples/corpus/tokenid.yaml --output /tmp/tokenid-corpus
uv run perf-benchmark dataset generate examples/corpus/prefix-hit-rate.yaml --output /tmp/prefix-corpus
uv run perf-benchmark dataset generate examples/corpus/prefix-hit-rate-blocks.yaml --output /tmp/prefix-blocks-corpus
uv run perf-benchmark dataset generate examples/corpus/string.yaml --output /tmp/string-corpus
uv run perf-benchmark dataset generate examples/corpus/tokenid-tokenize-prompt.yaml --output /tmp/tokenid-exact
# 文本包改 run-prefix.yaml；整数 prompt 包改 run-tokenize-prompt.yaml 的 data_files、服务地址与模型名后：
uv run perf-benchmark run examples/corpus/run-prefix.yaml
uv run perf-benchmark run examples/corpus/run-tokenize-prompt.yaml
```

精确前缀主动预热与冷暖对照复用同一份 `data.parquet`。先将
[`tokenid-tokenize-prompt.yaml`](../examples/corpus/tokenid-tokenize-prompt.yaml) 的 `model.path`
设为目标服务实际使用的 tokenizer 目录，再将产物路径、模型和 vLLM 地址填入两个 Run YAML。
运行步骤见[冷暖串行实验](experiments-and-control.md#串行实验与比较)。

`dataset prepare-trace` 负责六个生产 Trace 的本地来源读取、来源专属请求正文合成、验证与原子
发布。它输出 Parquet、`manifest.yaml` 与可编辑的 `input.yaml`；用法、下载来源与限制见
[生产 Trace](production-traces.md)。这些准备工作完全在 Run 外完成，Runner 不使用原始 Trace
或随机正文生成器。

## 数据流与内存边界

`stats` 和 `generate` 复用 Loader、Normalization 与公共 tokenizer。归一化后的 Arrow
metadata 在 64 MiB 内直接保留批次；超过该值后写入命令私有的临时 Parquet，再由单线程
DuckDB 以 512 MiB 排序内存限制输出 Arrow 批次。请求正文始终由临时 BlobStore 持有，
不会写入 metadata 排序文件。`generate` 在产出请求后重新分析准备包，`compare` 只读取
离线画像或 Run 的 ResultReader；四条命令均在 Run 测量路径之外。

同机、同一份本地随机生成包的离线分析对照：40,000 Turn 的墙钟时间从 3.28 秒变为
3.44 秒、峰值 RSS 从 437 MB 降为 383 MB；400,000 Turn 从 21.30 秒变为 25.97 秒、
峰值 RSS 从 2.32 GB 降为 1.80 GB。大数据集通过临时落盘换取较低峰值内存；这些是
客户端离线处理结果，不代表 serving 性能。

已知官方数据集的字段、时间单位、hash 块和因果关系继续由确定性代码严格校验。
[TypeSafe 的构建指南](https://docs.typesafe.ai/concepts/how-to-build-with-system-one.md)也将
确定性规则和副作用留给代码。若以后接入未知数据集，语义判断适合放在独立的离线
“字段映射建议”步骤：从已发现的候选字段中选择可能的时间、输入长度和会话字段，
保留概率与人工审核结果；正式准备仍须用明确、固定的映射和校验。当前没有引入模型调用。
