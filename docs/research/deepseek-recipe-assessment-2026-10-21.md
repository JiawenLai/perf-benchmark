# DeepSeek Recipe 是什么，perf-benchmark 可以借鉴什么

核查日期：2026-10-21。perf-benchmark 基于本地 `1cea4aa027c41337ae825e61d5810acda818fc84`；Recipe 基于官方仓库 `935817c66f5d6e64838f419692545f06787e485f`。本文是源码与文档分析，没有修改压测实现，没有进行后端性能或 TypeSafe 效果评测。

后续状态（2026-10-22）：输出事件分层已通过 [PR #69](https://github.com/Loading-Universe/perf-benchmark/pull/69) 合入。以下保留核查时点的分析；当前执行契约以 [Plugin runtime](../plugin-runtime.md) 为准，后续方案背景见 [输出事件分层分析](output-event-layering-plan-2026-10-21.md)。

## 1. 先给结论

**值得借鉴，当前最有价值的是协议与模型语义分层、明确的输出事件类型、token 计数来源，以及围绕这些契约的测试。直接把 Recipe 引进来替换我们的 Executor，收益和职责并不匹配。**

DeepInfer 配套的 **DeepSeek Recipe / `deepseek-recipe`** 是一套 Rust 库及 Python bindings，用于多种 API 协议与 DeepSeek 模型输入输出之间的转换。它把 API 请求变成统一的会话，再生成 prompt/token IDs；把模型输出解析后，转换成相应 API 的响应。模型推理、工具执行、HTTP 传输由调用方提供。[官方 README](https://github.com/deepseek-ai/deepseek-recipe/blob/935817c66f5d6e64838f419692545f06787e485f/README.zh.md)

它与我们 `dataset generate` 的 recipe 配置含义不同：我们的 recipe 描述负载生成方式、长度分布、历史和场景；DeepSeek Recipe 是可执行的协议与模型编解码库。[我们的负载生成实现](../../perf_benchmark/corpus/generation.py)

## 2. Recipe 在整个推理链路里做什么

可以把它理解成“API 世界与模型 token 世界之间的翻译层”。官方 DeepInfer 部署说明把 Recipe 放在请求协议与模型 token 序列的双向转换位置。[DeepInfer 部署说明](https://github.com/deepseek-ai/DeepInfer/blob/main/doc/inference_deployment_qa.md)

```mermaid
flowchart TD
    A[Chat Completions / Responses / Messages 请求] --> B[协议转换]
    B --> C[统一 Conversation 与生成选项]
    C --> D[DeepSeek 模板与 tokenizer]
    D --> E[Prompt / token IDs]
    E --> F[调用方提供的推理后端]
    F --> G[模型输出 / token IDs]
    G --> H[有状态输出解析]
    H --> I[正文 / reasoning / 工具调用 / 结束]
    I --> J[对应 API 的完整或流式响应]
```

例如，同一个带工具定义的问题从 Chat Completions 或 Messages 进入时，Recipe 先处理各协议的消息与参数差异，再交给同一套模型编码逻辑。模型返回 reasoning、工具名和参数片段时，先识别其模型格式，再组织成各 API 所需的事件；工具本身仍由调用方执行。这里的统一是**库所支持的协议语义**，不能据此推断所有厂商扩展都能无损互转。[官方 README](https://github.com/deepseek-ai/deepseek-recipe/blob/935817c66f5d6e64838f419692545f06787e485f/README.zh.md)、[流式响应说明](https://github.com/deepseek-ai/deepseek-recipe/blob/935817c66f5d6e64838f419692545f06787e485f/docs/streaming.md)

官方按职责拆分了这些组件：

| 组件 | 职责 | 对我们的意义 |
| --- | --- | --- |
| `deepseek-recipe-core` | 会话、消息、图片、工具等公共类型 | 公共语义由明确类型表达 |
| `deepseek-recipe` | API 协议转换、模型输出解析 | 协议和模型格式各有负责位置 |
| `deepseek-recipe-encoding` | DeepSeek V4 / V4.1 prompt 与 token 编码 | 模型编码与网络传输分离 |
| `deepseek-recipe-image` | 图片获取与预处理 | 媒体处理有独立边界 |
| `deepseek-recipe-python` | Python bindings，导入名 `deepseek_recipe` | 可复用 Rust 核心，无须再写一套 Python 解析 |
| `server-rs` / `server-py` | 使用 mock inference 的服务示例 | 演示接线方式，不能当作真实推理性能证据 |

来源：[官方组件清单](https://github.com/deepseek-ai/deepseek-recipe/blob/935817c66f5d6e64838f419692545f06787e485f/README.md)。

源码中的中间输出类型实际叫 `OutputChunk`，包含 `Start`、`Content`、`Reasoning`、`ToolCallBegin`、`ToolCallNamed`、`ToolCallArgumentsDelta`、`Finish`。`ChunkGenerator` 消费这些语义片段，产生各协议的输出。这使模型格式识别与 API 格式组织可以分开。[类型与接口](https://github.com/deepseek-ai/deepseek-recipe/blob/935817c66f5d6e64838f419692545f06787e485f/deepseek-recipe/src/stream/mod.rs#L66)

`OutputParser` 则是有状态的确定性解析器：有正文、JSON、reasoning、工具名/参数、结束等阶段，增量处理字节，并保留尚不能确定的缓冲。它解析的是模型输出格式；我们的 decoder 解析的是已经包装好的 API 响应，两者不能直接互换。[解析状态](https://github.com/deepseek-ai/deepseek-recipe/blob/935817c66f5d6e64838f419692545f06787e485f/deepseek-recipe/src/stream/output_parser.rs#L235)、[增量解析入口](https://github.com/deepseek-ai/deepseek-recipe/blob/935817c66f5d6e64838f419692545f06787e485f/deepseek-recipe/src/stream/output_parser.rs#L603)

### 需要看清的支持边界

- 当前模型编码面向 DeepSeek V4 / V4.1，API 支持 Messages、Chat Completions、Responses。不能据此把它视为任意模型的通用 tokenizer/template 实现。
- 结构化输出转换会校验和传递约束；是否真正执行约束解码，取决于调用方和推理后端。转换成功不等于输出一定满足 Schema。
- 图片处理针对相应 DeepSeek 版本。README 明确记录 V4 不接受图片，其转换会把图片替换为 `[Unsupported Image]`。这种语义变化不适合作为压测中的默认适配方式；压测应明确拒绝不支持的负载。
- Recipe 会解析或补全生成选项，例如未指定的输出长度上限。这适合服务端请求处理；我们要求输出目标明确，不能让转换库悄悄改变压测负载。

这些边界均来自[官方支持范围](https://github.com/deepseek-ai/deepseek-recipe/blob/935817c66f5d6e64838f419692545f06787e485f/README.zh.md)。

源码还有更具体的保真边界：Chat 请求 schema 说明未知字段会被忽略；Responses 的转换对部分不支持的 item/tool 有过滤行为；Messages 的部分服务端工具会被拒绝。对服务库可以有明确的转换策略，对我们的 verbatim 压测则不能默认套用。[Chat schema](https://github.com/deepseek-ai/deepseek-recipe/blob/935817c66f5d6e64838f419692545f06787e485f/deepseek-recipe/src/protocol/openai/chat_completion/request/schema.rs#L7)、[Responses 转换](https://github.com/deepseek-ai/deepseek-recipe/blob/935817c66f5d6e64838f419692545f06787e485f/deepseek-recipe/src/protocol/openai/responses/request/convert.rs#L716)、[Messages 转换](https://github.com/deepseek-ai/deepseek-recipe/blob/935817c66f5d6e64838f419692545f06787e485f/deepseek-recipe/src/protocol/anthropic/messages/request/convert.rs#L192)

## 3. 与我们现有架构的对应关系

我们的主要方向已经接近这种职责划分，并不需要为学习 Recipe 再增加一个 Stage。

| 维度 | Recipe | perf-benchmark 当前实现 | 判断 |
| --- | --- | --- | --- |
| 主要位置 | 服务端 API 与模型编解码之间 | 客户端准备负载、发送请求、记录测量事实 | 职责不同，无法整体替换 |
| 公共输入 | `Conversation` 等会话语义 | Normalization 生成 `TurnDraft`，准备层形成可执行输入 | 已有归一化边界，可借鉴类型表达 |
| 协议实现 | 各 API 转统一会话，再转相应 API 输出 | 各 Executor 构造目标请求并解析服务响应 | 保持协议插件所有权 |
| 传输 | 核心库要求调用方提供 HTTP | 公共 Rust HTTP runtime + 各协议 Rust decoder | 我们已实现关键分离 |
| tokenizer | DeepSeek 专用模板和编码 | 公共 `ModelTokenizer`，复用 HF fast tokenizer/chat template | 保留现有成熟依赖，按真实模型需求扩展 |
| 流式结果 | 模型输出先分正文、reasoning、工具调用等语义 | `Decoder.feed` 返回字符数、完成标记，另有零字符输出标记 | 这里最值得进一步明确公共语义 |
| 准确性目标 | 生成正确的模型输入与 API 输出 | 保真负载、计时、usage、成功/失败和统计口径 | 不应自动“修复”响应或补造测量事实 |

本地依据：[Normalization](../../perf_benchmark/plugins/normalization/openai_messages/__init__.py)、[Chat Executor](../../perf_benchmark/plugins/executor/openai_chat/__init__.py)、[公共 HTTP 请求准备](../../perf_benchmark/runtime/http/request.py)、[Rust runtime](../../perf_benchmark/runtime/http/rust_executor.py)、[Decoder 契约](../../perf_benchmark/runtime/http/rusthttp/src/lib.rs)、[公共 tokenizer](../../perf_benchmark/core/tokenization.py)。

我们现有依赖已经包含 `transformers`、`tokenizers`、`jinja2`，Rust 侧已有 `serde`、`serde_json`、`tokio`、`hyper`。协议解析和模板执行优先继续复用这些库；只有明确需要 DeepSeek 官方编码语义时，才有理由评估增加 Recipe。[Python 依赖](../../pyproject.toml)、[Rust 依赖](../../perf_benchmark/Cargo.toml)

## 4. 最值得借鉴：把输出语义与字符数分开

### 4.1 当前存在可直接定位的协议差异

公共 `Decoder` 的主要返回值是 `(i64, bool)`，分别承载本次字符数与完成状态；另有 `take_zero_char_streamed_output()`。HTTP runtime 在 `chars > 0` 或零字符标记为真时记录输出 sample。[Decoder 契约](../../perf_benchmark/runtime/http/rusthttp/src/lib.rs#L29)、[采样位置](../../perf_benchmark/runtime/http/rusthttp/src/http.rs#L322)

两个协议当前的处理方式不同：

| 情况 | Chat decoder | Responses decoder |
| --- | --- | --- |
| 正文增量 | 累计字符，建立输出采样 | 累计 `output_text.delta` 字符，建立输出采样 |
| reasoning 增量 | 累计 reasoning 字符 | 接受 reasoning 事件，但返回 0 字符，不产生对应采样 |
| 工具调用增量 | 累计工具名称/参数字符，并识别 streamed output | 工具参数 delta 设置工具标记，返回 0 字符 |
| 结构性事件 | 过滤 role-only、usage、结束帧等 | 接受列出的结构事件，返回 0 字符 |

依据：[Chat decoder](../../perf_benchmark/plugins/executor/openai_chat/rust/src/decoder.rs#L118)、[Responses decoder](../../perf_benchmark/plugins/executor/openai_responses/rust/src/decoder.rs#L114)。仓库的[Responses 协议样本说明](../../examples/protocol/README.md#L33)已经明确记录 reasoning 不产生计时 sample；[现有测试](../../perf_benchmark/plugins/executor/openai_responses/rust/tests/protocol.rs#L75)也保留了正文字符与 usage 分开的断言。因此，这属于**已记录的协议边界差异**，本报告没有把它冒称为新发现且已复现的运行故障。

这会限制跨协议指标的可比性。举一个纯说明用的时间线：请求发出后 100 ms 到达 reasoning，500 ms 到达首个正文。按当前解析路径，两种协议可能以不同事件启动首输出计时，即使背后模型行为相同。这里的 100/500 ms 是假设示例，不是测量结果。正式指标是否可用，还受输出类型、usage、事件数等条件约束。[现有指标契约](../serving-benchmark-metrics.md)

### 4.2 建议的最小设计

借鉴 Recipe 的方法，是先识别“这是什么输出”，再决定如何统计，而非让字符数同时承担输出语义。

1. 先写清一张公共事件判定表，覆盖正文、reasoning、工具名/参数、结构帧、usage、完成、错误，以及现有零字符 streamed output。
2. 在现有 Rust `Decoder` 边界采用一个紧凑的明确结果类型，分别表达输出种类、字符增量和完成状态。一帧可能含多类增量，不能强制假定每帧只有一种内容。
3. 协议插件负责识别事件；公共传输保留接收时间事实；Metrics 依据明确口径计算指标。正文字符数、首个模型输出、首个正文输出是不同概念，不能用一种数据相互代替。
4. 对外明确每个指标选择哪些事件。只有产品确实需要同时展示多种首输出延迟时，才增加相应指标，不先建设一整套通用事件平台。

这是对现有边界的改进建议，不是已实现功能。如果后续替换返回契约，应同步修改调用方与测试，直接删除旧签名和零字符旁路，不保留两套运行协议或兼容 wrapper。变更指标语义时同步更新当前契约说明；旧结果按既有版本检查拒绝，不编写迁移层。[项目修改纪律](../../AGENTS.md)

## 5. tokenizer：借鉴精确边界，避免改写压测事实

### 5.1 特殊 token 与普通文本的边界

DeepInfer 官方说明强调，Recipe 按特殊 token 分段，并行编码片段，以防止特殊 token 注入并降低长输入 tokenization 延迟。[DeepInfer 部署说明](https://github.com/deepseek-ai/DeepInfer/blob/main/doc/inference_deployment_qa.md)

源码为普通文本编码准备的 tokenizer 清除了 added vocabulary，并依据 prompt 的 `special_ranges` 区分普通片段和模板插入的特殊 token。可借鉴的是显式标注控制 token 的来源，而不是对所有文本做一次字符串替换。[tokenizer 构造与分段编码](https://github.com/deepseek-ai/deepseek-recipe/blob/935817c66f5d6e64838f419692545f06787e485f/deepseek-recipe-encoding/src/tokenizer.rs#L48)

值得学习的是：模型控制标记与用户普通文本具有不同身份，编码过程必须保存这种区别。这不代表它解决了所有自然语言 prompt injection，也没有证据表明它一定比我们当前 tokenizer 更快。

对我们而言，合适的应用是**离线生成与核对 DeepSeek 负载**：锁定模型版本、模板、tokenizer 和生成选项，对普通文本中出现特殊标记、工具历史、reasoning 前缀等情况进行精确 token 对照。不要在正式请求发送时自动转义、清洗或替换正文，否则测量的是被改写后的负载。

现有 `ModelTokenizer` 已使用本地 HF fast tokenizer，支持 `apply_chat_template`，并将 tokenizer 文件、模板和选项纳入 fingerprint。应先核对其实际编码结果与官方预期，再决定是否需要 DeepSeek 专用实现，不能只因上游也是 Rust 就替换。[现有实现](../../perf_benchmark/core/tokenization.py#L35)

### 5.2 “精确 token 数”仍然有来源边界

即使本地 token IDs 完全可重复，也只证明“本地给定模板、tokenizer、参数的结果”。服务端可能使用不同模板或处理方式，不能自动把本地数值提升为服务端实测 usage。

Recipe 还明确说明：流式 processor 附加 tokenizer 后，`reasoning_tokens` 可以通过重新编码 reasoning 内容得到。这个来源与后端直接报告的生成 token 数不同；采用类似功能时必须标明其计算方式。[官方支持范围](https://github.com/deepseek-ai/deepseek-recipe/blob/935817c66f5d6e64838f419692545f06787e485f/README.zh.md)

我们应保留当前原则：服务端 usage、本地估算、请求目标和未知值分开；缺 usage 就保留 unavailable，不能从字符数、SSE 事件数或本地重编码补造正式 token 指标。[本项目指标说明](../serving-benchmark-metrics.md)、[请求画像说明](../request-analysis.md)

## 6. 哪些适合复用，哪些不建议直接引入

| 用法 | 建议 | 原因 |
| --- | --- | --- |
| 学习公共类型、协议分层、输出状态机 | 优先 | 与我们当前扩展点一致，能减少语义散落 |
| 为 DeepSeek 准备离线 prompt/token 对照样本 | 按具体需求评估 | 官方模型编码可成为有用参照，但先确认版本和边界 |
| 作为可控 mock 服务的一个实现参照 | 可选 | 有助于构造多 API 输出；仍需独立断言，避免客户端与服务端共享同一错误 |
| 替换现有公共 Rust HTTP runtime | 不建议 | Recipe 核心要求调用方提供 HTTP，本身不解决我们的收流、取消、超时和计时职责 |
| 把所有原始请求先转换成统一 Conversation 再发出 | 不建议 | 会改变 verbatim 负载或丢失厂商字段，失去请求保真性 |
| 给 Embeddings / Rerank 等全部协议套同一会话模型 | 不建议 | 这些负载的语义并非 Conversation，当前没有这样的必要 |
| 因输入过长而隐式截断，或替换不支持的媒体 | 不采用 | 压测负载变化必须明确，不能静默获得“成功” |
| 为每次 SSE/JSON 解析调用智能模型 | 不采用 | 协议解析是确定性工作，还会引入延迟、外部依赖和不可重复行为 |

表中前两项来自 Recipe 能力与本项目现有边界的比较，是本报告的设计判断；不是已经完成的集成，也不是性能提升承诺。

## 7. 按 TypeSafe skill 评估智能判断机会

Recipe 本身的价值在确定性的类型和解析设计。TypeSafe 适合另一个问题：**已能读取数据，但需要判断某段内容“意味着什么”**。官方建议让代码掌握流程与确定性规则，模型回答窄、类型化的问题；候选值抽取模式也强调先由代码找候选，再选择并保留原始值。[TypeSafe 构建方法](https://docs.typesafe.ai/concepts/how-to-build-with-system-one.md)、[候选值抽取](https://docs.typesafe.ai/cookbooks/pre_parsed_value_extraction_cookbook.md)

### 机会一：未知数据集的离线字段映射建议

当前 `openai-messages` Normalization 明确要求 `id`、`token_name`、`created`、`messages` 等字段，并验证工具、模板选项与媒体 token 事实。这些已知格式的验证应保留。[具体代码](../../perf_benchmark/plugins/normalization/openai_messages/__init__.py#L44)

面对一个陌生数据集，可以先用现有 Arrow/JSON 工具列出 schema、候选字段和少量脱敏样本，再用 `Choice` 判断“哪个候选是会话 ID”“哪个是用户消息”“哪个是历史输出长度”。每个问题包含“无匹配/证据不足”，只选择已有字段路径，不让模型生成 token 数或补齐缺失正文。

建议结果应保存候选、证据、判断及不确定性。确认映射后形成明确的 Normalization 配置或插件，正式压测只运行确定性实现。这可以减少未来未知格式接入中不断堆叠的字段名猜测；**本次没有发现并验证一大段现有启发式代码可立即删除，也没有理由把现有严格 Normalization 改成模型推断。**

### 机会二：运行后诊断的证据选择

从 ResultReader 的不可变事实、服务错误和相关日志形成候选，让 `Choice` 选择下一步优先排查的方向，包括“证据不足”；用独立 `Noul` 判断某条日志是否支持某个具体假设。输出必须链接原始证据，并显示为诊断建议。

它不修改请求成功/失败、正式 usage、SLO 判定或调度参数，不自动重试。这样能辅助处理自由文本错误的语义，且保持 `请求事实 → Metrics → Saver → SQLite` 的测量边界。[本项目职责边界](../../AGENTS.md)、[已有离线诊断方向](../beszel-assessment-2026-10-19.md#7-typesafe适合辅助诊断不适合替换确定性解析)

两个机会都需要在本项目标注样本上验证误判、拒答、成本和端到端耗时；类型正确与概率集中不等于事实正确。目前没有 TypeSafe 效果或性能结论。

## 8. 推荐顺序与验收方式

**第一步：固定协议事件契约与测试样本。** 从现有 Chat / Responses 入手，涵盖正文、reasoning、工具参数、role-only、零字符输出、usage-only、终态缺失、错误、取消，以及同一事件被拆成不同网络片段。验证事实相同、接收时间不被解析重写、token 来源不变。先解决可比性的定义，再决定是否调整实现。

**第二步：只改已有 Decoder 边界所需的类型。** 如果上述口径需要区分多种输出，用紧凑结构携带最小信息，避免为每个 delta 构造完整会话或跨 Python 边界传递对象。维持协议插件与公共传输的现有分工，不新增 Recipe Stage、通用转换注册中心或兼容层。

**第三步：有 DeepSeek 专项负载时，再评估官方编码复用。** 用同一输入逐项核对 token IDs、模板选项、工具历史与特殊标记处理；单独测准备耗时、RSS 和首次加载。没有不一致证据或明确需求时，继续使用现有 HF 路径。

**第四步：独立评估离线 TypeSafe 字段映射。** 从少量代表性数据集开始，统计正确映射、歧义和拒答。它是一项独立的离线接入能力，不应成为 Decoder 改造的前置条件。

热路径改动的验收需要同负载、同计量口径比较客户端 CPU、RSS、可承受并发和尾延迟；保留现有准确性与性能门槛。本文只完成源码与文档核查，没有执行以上拟议实现或性能验收。

## 9. 来源与核查范围

- 官方 Recipe：[固定版本仓库](https://github.com/deepseek-ai/deepseek-recipe/tree/935817c66f5d6e64838f419692545f06787e485f)、[中文 README](https://github.com/deepseek-ai/deepseek-recipe/blob/935817c66f5d6e64838f419692545f06787e485f/README.zh.md)、[流式说明](https://github.com/deepseek-ai/deepseek-recipe/blob/935817c66f5d6e64838f419692545f06787e485f/docs/streaming.md)、[tokenizer 说明](https://github.com/deepseek-ai/deepseek-recipe/blob/935817c66f5d6e64838f419692545f06787e485f/docs/tokenizer.md)。
- 官方 DeepInfer：[部署 Q&A](https://github.com/deepseek-ai/DeepInfer/blob/main/doc/inference_deployment_qa.md)。其中性能表述属于上游描述，本报告未独立复测。
- TypeSafe：本次读取了 live docs index、构建方法与候选抽取 cookbook，没有编写集成或调用其推理服务。
- 本地证据：当前工作区的 Executor、Decoder、HTTP 采样、tokenizer、Normalization、依赖配置、协议样本与相关测试断言。核查期间工作区还有其他并行修改；本次仅新增本报告，没有编辑其他项目文件。已检查本报告的本地链接存在、代码围栏配对及行尾空白；未运行实现测试。
