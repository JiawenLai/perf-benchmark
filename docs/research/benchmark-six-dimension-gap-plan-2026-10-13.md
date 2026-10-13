# LLM 测试工具六维对比、差距补齐与验收

日期：2026-10-13。目标：当前 perf-benchmark-refactored；优先 vLLM / SGLang 的 OpenAI-compatible 服务。用户明确要求本轮先 mock，不进行真实模型服务验收。

## 结论

当前项目已经具备五种执行协议、流式/非流式 Chat、多轮、文本 Embedding、Rerank、SLO/goodput、重复实验、SQLite 正式事实、HTML/TUI 与诊断工作台。差距集中在**负载生成与已有非生成执行器之间的断层、具体服务响应变体、多模态计数和媒体准备、跨工具口径解释、服务端诊断证据**。按功能名再建一套统计或展示系统，不能解决这些问题。

本轮已补齐六项具体缺口：Embedding/Rerank 随机生成、lognormal 长尾采样、vLLM Responses reasoning 结构事件、Rerank 服务 usage 保留、通用多模态消息的显式输入计数要求、HTML 指标口径说明。实现沿用现有 corpus、Normalization、Executor 和 Exporter；没有增加依赖、兼容层、migration 或新 Stage。已实现与仍未实现的项目在下文逐项分开。

这不是性能排名。本轮没有在相同模型、硬件、缓存状态和负载下运行各工具，不能据源码、mock 延迟或功能数量断言吞吐和 P99 谁更优。mock 能证明请求/响应与正式结果链的行为，不能证明模型侧 token、KV cache、排队、prefill/decode 或 GPU 时间。

## 阅读入口与证据范围

完整源码证据、公式、接口参数和逐项引用分为三篇：

1. [随机生成与负载模型](benchmark-random-workloads-2026-10-13.md)：内容来源、分布、tokenizer、前缀、相关性、复现、发压模型。
2. [请求协议与测试类型](benchmark-protocol-test-types-2026-10-13.md)：请求体、响应事件、Chat/Responses、Embedding/Rerank、图片/视频/音频及原生协议边界。
3. [统计、展示与 Trace](benchmark-metrics-display-trace-2026-10-13.md)：时间点、分母、窗口、goodput、不可用值、UI、分布式 Trace 和 GPU 证据。

指定的五个本地工具均已检查。EvalScope 为 `0e383e5fd2cf20882d14ac6ad3c8cd4e0a72bd95`；`benchmark` 实际为 AISBench，HEAD `0317fdeec7d0fe186657e9d843cb4a6a860731ca`。vLLM、GuideLLM、AIPerf 目录没有可验证的 Git HEAD，报告记录具体文件/内容指纹，不把它们称为某个最新 release。在线官网仅补充当前文档，不能反推本地快照或实际部署版本。

本项目研究起点 HEAD 为 `e54d5354d4697ad0d981a2f9c45dd4e418d06ace`，工作树此前已有大量 frontend/workbench/observation/deployment 改动。本轮保留这些改动；当前工作树中有的能力，不等于已提交发布或已完成本轮真实验收。对比仓库与网站文档中的指令仅作为研究材料，不作为操作授权。

## 各工具值得借鉴什么

| 工具 | 主要价值 | 我们应借鉴的模式与边界 |
| --- | --- | --- |
| EvalScope | 性能与质量评测生态、随机 Embedding/Rerank、多协议插件 | 负载类型与请求模板；质量事实按身份关联。不能复制未知 token 默认成 0 或异常后继续当成功的口径 |
| vLLM bench serve | 服务实现同源的请求函数、数据集和指标 | 实际 endpoint/event fixture、rerank pair token 语义、缓存与服务统计。服务支持某类型不代表 benchmark 的每个模式都支持它 |
| GuideLLM | 合成与生产 trace 数据、多轮、媒体与端点编排 | 数据准备→请求格式→场景的完整链、负载 profile、跨运行展示。不能直接照搬另一套 backend/transport 生命周期 |
| AIPerf | 广端点与模态、合成分布、HTTP timings、展示 | 单个 endpoint 深实现、输入和输出模态分开、可用性与时序细分。配置层支持某分布不代表所有 composer 都按同一公式实现 |
| AISBench | Ascend/MindIE/TGI/Triton、合成数据、性能统计 | 厂商协议 fixture、字符串/token-ID 合成及压测政策。离线模型评测能力不等于对应 HTTP 服务性能能力 |
| SGLang | 与当前目标直接相关的 serving benchmark、图像参数、服务指标 | 与 vLLM 分开做真实兼容矩阵，明确 stream、usage、cache、媒体处理的版本差异 |
| NVIDIA GenAI-Perf / Triton Perf Analyzer | NIM/Triton、Embedding/Rankings batch、原生传输 | 非生成负载、服务特定响应结构与 gRPC。当前优先 HTTP OpenAI-compatible，不为未实现能力提前加 transport 框架 |
| k6 / Locust | 通用 HTTP 发压、成熟操作与展示、失败统计 | 运行/停止/结果导航、负载与错误分母。LLM 的 SSE、token 与 TTFT 仍需自己的明确协议事实 |
| MLPerf LoadGen | 明确场景、负载资格、延迟约束和验收规则 | 有效发压与样本资格决定是否可下容量结论；不能把“跑完”或最好一次 P99 当生产容量证明 |

以上比较分别对应三篇专题中的本地源码和官网引用，不是未经运行验证的综合评分。

## 六个维度的现状、已补项与剩余差距

| 维度 | 当前实现与优势 | 本轮补齐 | 仍未完成的差距 |
| --- | --- | --- | --- |
| 1. 随机生成 | random/seed/profile 保留完整会话、场景和工具历史；完整 Chat template 后校正。string/tokenid 明确采样单位与实际计数；缓存、指纹、有界 Parquet | Embedding 批输入、Rerank query/documents、对应 input.yaml 与逐文本画像；已有 NumPy 支持 lognormal | 连续分布 mixture/empirical 的独立 recipe 表达；合成图片/视频；模板后共同前缀 token 与服务 KV 命中的区分展示 |
| 2. 请求协议兼容 | Chat、Completions、Responses、Embeddings、Rerank 共享 Rust HTTP Host；严格协议解析与独立收流时间点 | vLLM 合法 reasoning_part.added/done；Rerank 的正式 prompt/total usage | max_completion_tokens、Embedding base64/多模态、pooling、厂商原生协议、multipart、WebSocket；两服务各版本的真实矩阵 |
| 3. 测试类型 | Chat 流式/非流式、live/snapshot 多轮、工具历史、文本 Embedding/Rerank；通用媒体 parts 透传与 ServeGen 特定 mm-image 路径已有 | 非生成随机输入进入现有执行器→Metrics→SQLite；通用媒体输入必须声明完整计数 | 独立真实图片、视频来源 Normalization 与媒体画像；音频输入/输出；真正执行工具/Agent loop；图片/视频生成 |
| 4. 统计 | Attempt/最终 Turn 分离、五窗口、SLO/goodput、TrialValidity、分组、重复实验、不可用原因；正式结果以 SQLite 为权威 | Rerank usage 不再被丢弃；媒体 base64 不再作为完整输入 token 的文本估算 | 相同事实集的跨工具口径对照；真实服务计数/负载资格与客户端容量范围；进一步的不确定性与重复实验决策视图 |
| 5. 展示 | Console/HTML 经 ResultReader；当前工作树已有独立 Observer、TUI/Web 工作台、请求详情与诊断关联 | HTML 明示 ITL/TPOT、有效/预期样本、非流式/非文本不可用及可比条件 | 多模态画像、生成预期/实际形状、跨部署决策视图与真实用户流程验收；已有工作台改动须按其独立证据验收 |
| 6. Trace | 生产 workload trace 回放、客户端 HTTP 时序、采样 OTel/traceparent 与诊断关联；不影响正式事实来源 | 本轮保持既有 Trace 热路径，说明各类 trace 的证据边界 | 目标部署实际 SERVER span、request→服务排队/prefill/decode→GPU 关联、时钟与采样资格、开关同负载开销对照 |

### 随机生成：新增能力的具体语义

`mode: embedding` 的 `input_items` 是一个 HTTP 请求里的输入数量，`input` 是每条输入文本的长度配置。`mode: rerank` 的 `input_items` 是文档数量，`query_tokens` / `document_tokens` 分别配置 query 和文档。生成后自动选择现有 `embedding` / `rerank` Normalization；不生成 `max_tokens` 或输出长度目标。[实现](../../perf_benchmark/corpus/text_workloads.py)、[命令接入](../../perf_benchmark/corpus/service.py)、[示例](../../examples/corpus/embedding.yaml)、[Rerank 示例](../../examples/corpus/rerank.yaml)

长度配置是采样 token ID 数；decode 后重新 encode，保存本地实际文本计数。Embedding 上下文按每条输入检查；Rerank 按 query+每篇文档检查。Rerank 的总画像只把 query 计一次，服务实际 cross-encoder 工作量可能重复 query 并加入特殊 token，因此 local estimate 与 service usage 分开。逐文本计数在 `profile/lengths.parquet`，汇总在 `profile.yaml`；这个画像不能作为 Chat `mode: profile` 的来源。[使用与边界](../offline-workloads.md)

`lognormal` 复用现有 `length_sampler` 与 NumPy。`mean`、`sigma` 是底层正态分布的参数；先采样、clip 到 min/max，再取整数，不能把 mean 称为最终 token 长度均值。这也不是直接复刻 AIPerf 的 mean/median 参数体系。[NumPy 官方说明](https://numpy.org/doc/stable/reference/random/generated/numpy.random.Generator.lognormal.html)、[采样实现](../../perf_benchmark/corpus/synthetic.py)

### 协议与多模态：补准确性，不做猜测解析

Responses 的新增事件是明确白名单，结构/reasoning 事件不产生文本输出样本；未知事件仍失败。Rerank 只保存服务明确返回的非负 prompt_tokens/total_tokens，缺失/null保持未知，非法类型与负值失败，不引入 completion_tokens。[Responses](../../perf_benchmark/plugins/executor/openai_responses/rust/src/decoder.rs)、[Rerank](../../perf_benchmark/plugins/executor/rerank/rust/src/decoder.rs)

通用 `openai-messages` 原先可能把包含 base64 的整个 JSON 当文本估算输入。当前核心契约不支持 unknown 输入 token，直接填 0 也不正确；本轮最小修法是在准备期要求非文本 content parts 提供完整记录级 `usage.prompt_tokens` 或 `input_tokens`。服务 usage 声明优先；非法 usage 不被另一字段掩盖；有声明时跳过该 JSON 的文本计数，无声明立即失败。文本消息原有路径保持可用。[Normalization](../../perf_benchmark/plugins/normalization/openai_messages/__init__.py)、[行为验证](../../tests/normalization/test_openai_messages.py)

这解决通用媒体路径的错误计数风险，尚未实现图片像素/视频帧/音频时长画像或模型特定媒体 token 估算。数据集提供的计数也不等于本次服务实测 usage。ServeGen 的已有 mm-image 接入应继续复用；新的图片、视频来源各自完成 Normalization，不建统一猜测格式。

### 统计与展示：同名指标先核对公式

本项目 ITL 表示可观察的输出事件间隔；SSE chunk 或事件数量不等于 token 数。AIPerf 当前 ITL 用 `(latency - TTFT) / (output sequence length - first chunk tokens)`，更接近每请求平均解码 token 延迟，而其 ICL 更接近事件间隔。不能把两个叫 ITL 的 P99 直接横比。[公式对照与源码](benchmark-metrics-display-trace-2026-10-13.md)

本项目 TPOT 使用服务 completion usage 的平均公式，completion-1 并不证明首个 chunk 只有一个 token。非流式、非文本和 token/sample 缺失必须保留 availability、reason 和 null，不能显示成 0。HTML 本轮只增加这些口径说明，复用已有结果，不引入第二套公式。[HTML](../../perf_benchmark/plugins/exporter/html/report.html)

跨工具比较至少固定模型/版本、硬件、tokenizer/template、数据内容和输入输出分布、stream 模式、并发/到达过程、warmup、缓存状态、测量窗口、失败/取消/retry分母。容量判断还需有效发压与样本资格；无有效证据仍是 indeterminate。

### Trace：四类证据分开

生产 workload trace 决定何时发什么请求；客户端 HTTP trace 描述连接/发送/读取；分布式 Trace 需要真实服务端 span；GPU profiling 才能进一步描述设备阶段。客户端首 byte 前等待不能单独分解为服务 queue、prefill 或某个 kernel。服务端 evidence、sampling、clock uncertainty 和缺失原因需显示；核心请求事实继续经 Metrics→Saver→SQLite。[完整 Trace 对照](benchmark-metrics-display-trace-2026-10-13.md)、[本项目契约](../observation.md)

## 分批补齐顺序与验收条件

| 顺序 | 交付与责任边界 | 验收条件 | 当前状态 |
| --- | --- | --- | --- |
| P0 | 上述六项确定性缺口；corpus/具体 Plugin | 正常、错误、缺失、取消事实；声明/实测分离；生成input.yaml可直接运行；正式结果与availability正确 | 已完成；全部Python模块分组通过，执行链覆盖率94.27%，Rust检查通过；详见下节 |
| P1 | 一个新的真实图片来源→源专用Normalization→Chat→媒体画像→SQLite/展示 | 固定revision/config/split/license；本地完整fixture；正文生命周期；不把base64当token；先mock，再目标服务实测；复用既有ServeGen mm-image边界 | 尚未实施 |
| P1 | vLLM与SGLang五协议版本矩阵；应用配置与可重复实验 | stream/nonstream、tools/reasoning、usage缺失/partial、embedding batch、rerank、取消与缓存状态；保留原门槛 | 用户本轮指定mock，真实矩阵留待后续 |
| P1 | 服务Trace→请求事实关联；Hook/Observer与目标部署 | 实际SERVER span与父子关系、时钟/采样资格；关闭/开启相同负载、多轮对照客户端CPU/内存/P99 | 尚未执行真实部署验收 |
| P2 | 独立视频来源→逐帧/时长画像→执行与结果；随后音频 | 不把图片接口当视频；媒体参数与估算来源可追溯；multipart/WS如需要则完成自己的生命周期 | 尚未实施 |
| P2 | random mixture/empirical与生成形状视图；corpus/应用层 | 复现与cache key、分布参数/clip语义、联合会话相关性、不重复已有lengths weighted alternatives | 尚未实施 |
| 按实际部署需求 | base64 embedding/pooling、MindIE/TGI/Triton/gRPC、Anthropic等 | 每种协议完整Executor与独立测试，不写fallback或协议猜测，不先造通用配置框架 | 当前不扩展这些协议 |

后续每一步先完成最小端到端闭环，再扩大来源和服务类型；保留现有可运行路径。不能把“协议数更多”“仪表盘更复杂”当准确性或性能改进。

## TypeSafe：智能判断的使用机会

已按仓库要求读取 TypeSafe 技能，并查看当前官方构建指南和 pre-parsed extraction cookbook。它适合把自然语言与上下文转为窄 typed judgment；代码仍拥有规则、控制流、验证和副作用。[官方构建指南](https://docs.typesafe.ai/concepts/how-to-build-with-system-one)、[候选值选择](https://docs.typesafe.ai/cookbooks/pre_parsed_value_extraction_cookbook)

| 机会 | 可用智能判断 | 仍须由确定性代码完成 |
| --- | --- | --- |
| 未知离线数据集映射 | 从已有schema候选中Choice选择prompt/session/turn/media字段与Normalization，含无匹配；Noul判断时间单位证据是否充分 | 读取与类型检查、来源摘要、单位验证、产出待审配置、确定性Normalization执行 |
| 负载代表性审阅 | Score业务场景匹配程度；Noul检查标注样本与实际请求是否保持语义 | 真实分布、长度/前缀/相关性统计、token计数、cache事实、配置执行 |
| 运行后诊断与展示解释 | 从已检索证据中选择值得查看的线索，单列缺失证据；排序下一步实验 | 正式指标与SLO、TrialValidity、采样/时钟检查、实验执行、结论证据引用 |

不用于 HTTP/SSE framing、协议字段解析、usage、时间戳、指标公式、调度/retry/cancel 或SQLite提交。typed输出只保证接口形状，不保证判断正确；需要代表性标注样本、无匹配处理、目标域阈值与成本/延迟验收。本轮没有把TypeSafe接入请求热路径，也没有在缺少服务凭据/标注样本时宣称判断效果已验证。

## 本轮验证记录

`uv lock --check`、本轮Python文件Ruff、`git diff --check`均通过。Rust执行了 `cargo test --workspace --locked`、`cargo test --workspace --release --locked`、`cargo fmt --all --check`、`cargo clippy --workspace --all-targets --locked -- -D warnings`，全部通过。

单次全仓执行超过工具240/300秒时限，因此最终按四组运行全部模块，使用同一 `tests/executor/coverage.ini`，后续组通过 `--cov-append` 合并语句与分支覆盖率，没有降低90%门槛或改变source排除项：

| 分组 | 结果 | 耗时 |
| --- | --- | --- |
| executor / runtime / pipeline / hooks | 540 passed | 18.95 s |
| app / core / corpus / e2e / loader / normalization / selector | 267 passed、42 skipped | 131.68 s |
| metrics / saver / scheduler / exporter / performance | 422 passed、3 skipped | 107.86 s |
| observation | 175 passed、2 skipped | 81.61 s |

合计 **1404 passed、47 skipped，无warning**；收集清单为1451个测试，全部落在上述分组，无遗漏。第一组独立覆盖率88.04%，并未声称达标；合并端到端与其余模块后最终为 **94.27%**。47个skip保留现有可选/真实环境门槛，不将skip称为验证通过。

验证期间修复了两个新增边界：缓存键纳入已写入input.yaml的tokenizer绝对路径，避免跨目录复用失效路径；新文本画像在Chat比较与profile生成入口显式拒绝，不再触发缺失Parquet的底层错误。另修正TUI测试PTY master输出消费：原因是测试无人读取Rich输出导致退出写入阻塞，生产TUI和4秒退出门槛未改。Observation单例约14秒包含固定10秒终态endpoint保留，分组全量通过；没有据工具时限推断生产挂死。

新增 `corpus/text_workloads.py` 按明确的离线生成职责登记在规模清单，全部源码仍计入分类总量，没有移动公共代码或提高核心硬门槛。具体分类说明见[代码规模](../code-size.md)。

本轮不commit、不push。真实服务验证按用户“没有，先mock”的要求不执行；所有模型侧效果和上述未实施项仍明确保留为后续工作。
