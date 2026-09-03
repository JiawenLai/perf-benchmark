# 离线测试负载构造

`dataset stats/generate/compare` 与 `run` 是同一个项目的独立入口；离线命令不创建
Coordinator，不创建 Scheduler/HTTP runtime，也不增加第九个 Stage。所有 tokenizer、数据、
画像和内容生成都在本机执行，不下载模型、不执行 remote code、不训练模型、不执行工具。

## 模块边界

| 模块 | 所有权与复用 |
| --- | --- |
| `dataset_tools/source.py` | 完整复用 Loader 和 Normalization；独立持有无订阅事件上下文与临时 BlobStore；拒绝 live history 和非聊天输入 |
| `core/tokenization.py` | Normalization 与离线工具共用的本地 Transformers tokenizer：文本批量计数、编解码、chat template/options、普通词表与模型指纹；不依赖 StageContext 或 Plugin |
| `dataset_tools/requests.py` | 固定 snapshot/工具链验证、调用共享模板编码、最多 32 次精确长度修正；不自行加载 tokenizer |
| `dataset_tools/profile.py` | 完整 Session 结构、逐轮联合长度、角色/场景 unigram/bigram、消息与 token 前缀关系；DuckDB 聚合 Parquet |
| `dataset_tools/generation.py` | random/seed/profile 三个内容实现，共用场景组合、历史构造、最终计数和 Parquet writer |
| `dataset_tools/compare.py` | 画像差异及 ResultReader 结果比较；只读，不访问服务、不操作缓存 |
| Executor `openai_chat/content.py` | runtime 与离线分析共享的 snapshot/recorded-history 装配语义；不让离线模块自己解释历史 |

OpenAI wire 中的 `tool_calls.function.arguments` 保持 JSON 字符串；模板计数前转换为
HF 要求的对象，不改写发送正文。依据：[HF 工具调用格式](https://huggingface.co/docs/transformers/chat_extras)。

共享 `ModelTokenizer` 只接受本地 tokenizer 目录，使用 `AutoTokenizer` 的 fast 实现；禁止
下载和 remote code。`normalization.settings.tokenizer_path` 与离线 `model.path` 都指向目录，
不是单个 `tokenizer.json` 文件。普通文本计数不要求 chat template；完整聊天计数必须有模板。
Normalization 仍按适配器的文本/JSON 口径补充估算，离线构造则应用完整模板严格验长。
模型上下文预算、prompt 注入及生成策略属于离线构造规则，不进入共享 tokenizer 模块。
上下文预算在生成 manifest 中单独记录，不参与 tokenizer 指纹；切换到共享实现后，已有
画像需要重新执行 `dataset stats`，不兼容旧的指纹契约。

离线读取只物化不含正文的 normalized metadata。按 Session 重建当前请求，分析结束前保留
BlobStore；正文/tokenization、DuckDB、SQLite 读取在线程内执行。Parquet 以 128 行批写；不把
整个语料正文或全部 token 序列长期存入 Python。单个 Session/请求及其局部计数仍需内存。
DuckDB 使用 512 MB 内存预算，连接由一个线程独占。画像关联模型仅为一阶，不是语义模型。

离线读取默认使用命令拥有的临时 HF cache；显式 `loader.settings.cache_dir` 才保留可复用
cache。取消时等待持有资源的线程退出，再清理目录和 mmap，不在后台留下写入任务。
目录在同一文件系统的临时路径完成后发布，拒绝覆盖已有目标。生成阶段失败不发布半成品。
各产物目录是私有权限目录；显式复用的 HF cache 也应由操作者配置私有权限。

## 运行三个示例

先离线安装锁定依赖，并准备本地 tokenizer。仓库示例使用
`repository/tokenizer/qwen3-5`，只有 tokenizer，不加载推理权重。根据实际部署修改模型目录、
上下文上限和模板选项。以下在项目根目录执行，生成目录不得已存在：

```bash
uv run perf-benchmark dataset stats examples/dataset-tools/stats.yaml --output examples/dataset-tools/source-profile
uv run perf-benchmark dataset generate examples/dataset-tools/random.yaml --output examples/dataset-tools/generated-random
uv run perf-benchmark dataset generate examples/dataset-tools/seed.yaml --output examples/dataset-tools/generated-seed
uv run perf-benchmark dataset generate examples/dataset-tools/profile.yaml --output examples/dataset-tools/generated-profile
```

`stats.yaml` 的 `source` 直接使用现有 loader/normalization binding。指定 `multi_turn: true`
保留 Session；`snapshot` 与固定 `recorded` history 都可分析。缺少输出数据保持 null，不补零。
已知参考输出区分 `dataset_count` 与 `tokenized_reference`。输入长度重新按完整模板计算，
不使用 normalization 的裸文本/JSON 估算作为画像中的完整长度。

stats 的可选 `baseline: {output_policy: fixed}` 显式导出 `baseline/data.parquet`，保留原始
完整消息并补充精确输入计数，用于真实样本对照。它不是内容生成模式；不指定就不导出原文
数据集。参考输出计数与本次请求目标分开保存；缺少请求目标必须在 baseline 中指定
`output_tokens`，不能拿历史答案长度代替。此选项和所有画像都应按敏感数据处理。

## Recipe

必填 `mode`、整数 `sessions`、整数 `seed`、`model.path`、整数 `model.context_tokens`。
`model.template_options` 支持布尔 `add_generation_prompt`（默认 true）和 `enable_thinking`；
这两项同步写入请求，指纹包含 tokenizer 文件、完整模板与选项。禁止动态下载或自定义
remote code。换 tokenizer/模板不能继续消费旧画像。

`random` 和 `seed` 的 `lengths` 是带权重的完整 Session 序列：

```yaml
lengths:
  - weight: 3
    turns: [{input_tokens: 2048, output_tokens: 256}]
  - weight: 1
    turns: [{input_tokens: 4096, output_tokens: 512}, {input_tokens: 8192, output_tokens: 1024}]
```

只有一种序列即固定负载；不使用 `k` 单位或任意分布表达式。`profile` 从画像中抽取完整
Session，不独立抽输入、输出或轮次，不接受替换联合结构的 `lengths`。源请求目标缺失时，
recipe 必须显式给 `output_tokens`；给出时统一覆盖所有轮次的输出目标。

场景按 Session 带权选择，`user` 变体按 Turn 带权选择：

```yaml
scenarios:
  - name: coding
    weight: 3
    system: [You are a coding assistant., Explain changes briefly.]
    user: [{prefix: "Review this code:\n", suffix: "\nSuggest a patch."}]
    shared_prefix_tokens: 128
    prefix_groups: 2
```

system 多段按顺序合成一条；已有 system 内容保留。`history` 可放固定消息、tool calls 和
tool results，`tools` 放函数定义。默认修改最后一个 user 消息的可变区域；`user_index`
可以显式选定 system 组合后消息数组中的另一条 user。历史、prompt、工具 schema、参数 JSON
及工具返回不为凑长度截断。非法 ID/角色顺序/参数 JSON、未完成工具链和多模态均拒绝。

同场景 Session 按 `session_index % prefix_groups` 共用相同生成前缀。输入长度目标是整个
请求，不只是可变文本长度；`shared_prefix_tokens` 是采样规模，解码后完整请求仍重新计数。
profile 识别相同 system 和消息前缀，以稳定分组生成相同前缀。显式场景名必须匹配画像的
首轮类别，结构在该类别内整组抽样；不指定场景时使用源画像类别。
已生成前缀的最终文本在命令私有的临时 DuckDB 中复用，而不是重新解码修正前的 token；
若共享消息同时要求冲突的 prompt/精确长度，明确失败，不悄悄破坏复用关系。

| 模式 | 内容来源 | 不保证 |
| --- | --- | --- |
| random | 目标 tokenizer 的普通 token，排除特殊 token | 自然语言/代码语义 |
| seed | 少量本地样本的连续 token 片段，按需组合，不打散全部 token | 拼接后代码可编译 |
| profile | 按角色/类别的一阶转移分布；默认 5% unigram 混合，稀疏转移回到 unigram | 业务语义、匿名性 |

输入构造严格经过：固定内容 → prompt 组合 → 完整 chat template → 可变文本长度修正 →
重新编码。最多 32 次，无法精确匹配或 `input + output > context_tokens` 就失败。
普通 token 解码再编码可能改变数量，不能用采样 token 数替代最终计数。
依据：[HF chat template](https://huggingface.co/docs/transformers/chat_templating)、
[vLLM v0.20.1 长度修正](https://docs.vllm.ai/en/v0.20.1/api/vllm/benchmarks/datasets/datasets/#gen_prompt_decode_to_target_len)。

random/seed 的后续轮次使用离线生成的固定 assistant 历史；profile 重建采样的固定历史。
每个 Turn 写出完整请求 snapshot，压测串行执行同一 Session，但下一轮绝不采用服务刚返回
的内容。工具记录仅用于请求回放，不调用真实工具。

## 文件与字段契约

画像：`profile.yaml`、`structures.parquet`（整组结构与联合长度）、`lengths.parquet`、
`tokens.parquet`（分组 unigram/bigram）、`prefixes.parquet`。token 前缀在明确记录的
1/8/32/128/256/1024/4096 深度统计；不是完整前缀 trie，也不是服务端缓存命中率。

生成产物：`data.parquet`、`manifest.yaml`、输入 binding `input.yaml` 和对最终文本重新分析的
`profile/`。稳定 ID、Session ID、逐轮时间顺序、完整消息、工具和目标长度可经现有八阶段
Pipeline 读取。JSON 嵌套消息使用 Arrow JSON extension，不输出 Turn JSONL。

| 字段 | 含义 |
| --- | --- |
| `reference_output_tokens` | 历史/参考输出长度，可缺失 |
| `requested_output_tokens` | 本次请求目标或上限；逐 Turn 优先，其次显式 `request_defaults.max_tokens` |
| `usage.completion_tokens` | 服务实际报告的生成长度；未报告就保持 unavailable |

Executor 不再把 reference 隐式变成 `max_tokens`；LongBench 的 `output_tokens` 配置属于
请求目标。SQLite schema 版本为 3，旧文件拒绝读取/追加，不提供迁移或兼容层。`all` Selector
按完整 Session、稳定源顺序及 turn_order_key 保留全部记录，不要求参考答案。

## 真实服务与相似性验收

修改 `examples/dataset-tools/run.yaml` 的服务地址与模型名后显式运行：

```bash
uv run perf-benchmark run examples/dataset-tools/run.yaml
uv run perf-benchmark dataset compare examples/dataset-tools/compare.yaml
```

仅比较画像时移除 compare 配置的 `runs`。生成/分析/比较命令均不会启动请求。
离线工具不保存任何服务凭据；benchmark 鉴权继续用现有 Executor 环境变量设置。

`output_policy: fixed` 在发送时启用 `ignore_eos: true`，`max_tokens` 来自逐轮目标；
显式 stop/stop_token_ids、冲突的 ignore_eos、替代 max_completion_tokens 或 Hook 改写定长
契约都会失败。`natural` 不强制 EOS 忽略，不能与 fixed 混合出结论。
服务返回的 `prompt_tokens`、`completion_tokens`、`finish_reason=length` 都匹配才通过定长
检查；HTTP 错误、缺 usage、长度不符都不能冒充通过。
[vLLM SamplingParams](https://docs.vllm.ai/en/latest/api/vllm/sampling_params/) 的 ignore_eos
只处理 EOS，并不保证其他停止条件失效。

性能对照步骤：

1. stats 显式导出真实样本 baseline；由同一画像生成 profile 负载。
2. 准备两份 run 配置，分别指向 `source-profile/baseline/data.parquet` 和
   `generated-profile/data.parquet`。保持模型部署、调度、并发、温度、输出策略等一致。
3. 至少执行三对独立 Run，顺序为 real-1 → generated-1 → generated-2 → real-2 →
   real-3 → generated-3，每次使用独立 SQLite 路径。
4. 操作者核实部署版本、服务端 tokenizer/chat template、调度以及可比缓存状态。
   可以统一禁用 prefix caching，也可采用有记录的统一预热；离线命令不清服务缓存。
5. compare 配置按实际执行顺序列出六个结果。核实后填写相同条件并显式设
   `conditions_verified: true`。默认示例 false，会报告不可比。

比较器通过 ResultReader 读取结果；同时检查 SQLite 记录的真实执行参数指纹、scheduler
指纹/并发和 tokenizer 身份。部署版本和缓存状态仍只能依赖操作者核实，报告明确标注这个
证据边界，不把标签当作服务自动探测。条件缺失、不一致、重复使用同一结果文件、缺少重复
或未交替执行时报告 not_comparable。一次文件只接受一个 Trial，不能混合 sweep 结果。
对照指标读取该唯一 Trial 的 overall 窗口，而不是 Run 层；没有或存在多个 Trial 时不挑选
其中一轮或混合计算，指标保持 unavailable。真正缺失或被标记不可用的统计值也不会补零。

统计层报告离散经验分布 TV 距离、整组长度关系、角色/场景 token 分布和前缀复用比例；
性能层报告 TTFT/TPOT/E2E、请求吞吐、失败率的均值偏差与重复波动。缺失指标不补零。
默认没有通用“可上线”阈值；仅显式 `max_relative_deviation` 能产生用户阈值通过结论。
零基准不能计算相对偏差，必须保留 unavailable，不硬凑百分比。

内容画像、种子、固定 system/tool 记录和生成数据都可能泄露敏感内容；统计化不等于脱敏。
统计相似不能证明生产性能相同，尤其是有内容相关推理路径的模型。

## 自动验证

```bash
uv lock --check
uv run pytest
```

本地测试覆盖阻断网络条件下三种模式、回读与全 Pipeline mock、精确长度修正/失败、工具
历史、缺失参考数据、联合抽样、原子发布和取消等待。mock 只验证客户端契约，不是真实服务
定长或上线验收。真实服务测试按 OpenAI-compatible 接口执行，不按 vLLM、SGLang 或 Ollama
分类；更换部署只需调整连接和本地 tokenizer。仍需显式开启，未开启时 skip；开启后缺少
必需配置或服务请求失败则报错，不用 skip 隐藏配置问题。

```bash
PERF_BENCHMARK_REAL_E2E=1 \
PERF_BENCHMARK_OPENAI_URL=http://127.0.0.1:11434 \
PERF_BENCHMARK_OPENAI_MODEL=qwen3.5:0.8b \
PERF_BENCHMARK_OPENAI_TOKENIZER="$PWD/repository/tokenizer/qwen3-5" \
uv run pytest tests/dataset_tools/test_openai_compatible.py -rP
```

该测试真实发送固定工具历史，并交替执行六个 fixture 对照 Run。默认使用 `natural` 策略，
校验 SSE、服务 usage、结束原因以及逐轮 `max_tokens` 上限，不强制服务实现 `ignore_eos`。
本地 tokenizer 必须支持聊天模板和工具历史；服务需支持工具消息及测试请求的上下文长度。
本地模板计数与服务 prompt usage 的差异会报告，通用接口通过不等于定长通过。

严格定长验收在同一个测试入口显式设置 `PERF_BENCHMARK_OPENAI_OUTPUT_POLICY=fixed`：
保留 `ignore_eos` 和完整输入/输出长度、`finish_reason=length` 的严格校验，不支持参数、
缺 usage 或长度不符都失败，不自动降级为 natural。`ignore_eos` 是服务扩展，不属于通用
接口保证；[Ollama 接口字段](https://docs.ollama.com/api/openai-compatibility) 与
[vLLM 采样参数](https://docs.vllm.ai/en/latest/api/vllm/sampling_params/) 应分别按实际能力核实。

`PERF_BENCHMARK_OPENAI_DEPLOYMENT` 和 `PERF_BENCHMARK_OPENAI_CACHE_STATE` 是可选的
操作者核实声明；同时提供才将对照条件标记为已核实。未提供仍执行全部真实请求及对照流程，
但性能报告保持 `not_comparable`，接口测试通过不代表性能相似性通过。测试不启动服务、
下载模型、清缓存或回退到 mock，不新增测试用例，也不保留旧 VLLM 环境变量别名。
