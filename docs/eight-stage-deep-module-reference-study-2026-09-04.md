# 八 Stage 深模块重构参考研究

日期：2026-09-04

## 研究问题与结论

本研究只回答一个架构问题：怎样使“同一契约下增加实现”保持局部，同时只让领域事实、
生命周期或测量合同的变化形成受控的纵向改动。

结论是保留八个异构 Stage，并为每个 Stage 建立 `Host + Plugin` 边界：

- Host 固定该阶段不可由插件改变的生命周期、资源、测量和数据不变量；
- Plugin 只实现该阶段真正的业务变化轴；
- 跨阶段交接使用命名的、强类型事实和值对象，不让下游解释上游的字符串参数；
- 仓内实现继续使用单一显式 catalog；配置 schema 与 factory 绑定在同一个
  `PluginSpec`，不再建立第二套 Args registry；
- 新增同契约实现允许改插件目录、catalog 的一行显式导入、插件测试和可选示例；
  只有新增或改变领域事实、生命周期状态机、测量时间点、公式、单位或窗口，才允许
  修改 contracts、runtime、metrics、schema 和 reader 的纵向链路。

这不是从某一个项目复制出的框架。下面每项结论都区分了源码观察、采纳部分和拒绝部分。

## 样本、版本与核对方式

| 项目 | 本次核对版本 | 核对方式 |
| --- | --- | --- |
| GuideLLM | `0326efd44cd35e9a21e20cd88e09de5a677c973b` | GitHub 不可变 commit；本地 `guidellm-main` 无 Git 元数据，因此不以本地目录证明版本身份。 |
| EvalScope | `0e383e5fd2cf20882d14ac6ad3c8cd4e0a72bd95` | 本地 Git HEAD 与 GitHub 同一 commit。 |
| AISBench | `0317fdeec7d0fe186657e9d843cb4a6a860731ca` | 本地 Git HEAD 与 GitHub 同一 commit。 |
| inference-perf | `983fdef3161671d32d8364fb618dd9f4280b5266` | 从官方仓库按 commit 拉取并核对源码。 |
| genai-bench | `7fd04d8c53b1df20450019fb7eedec0c4caec24f` | 从官方仓库按 commit 拉取并核对源码与开发说明。 |
| llmperf | `f1d6bed47e4501b0e371082b41601b59ab55269f` | 从官方仓库按 commit 拉取并核对源码。 |
| ollama-benchmark | `f9a5edb6554be2d425d6b16f7b740c1524d062a0` | 从官方仓库按 commit 拉取并核对源码。 |
| vLLM | 本地源码快照，无 Git 元数据 | 只作为源码模式参考，不宣称 commit。关键文件 SHA-256 记录在下文。 |

GuideLLM 的比较表把 inference-perf、genai-bench、llmperf、ollama-benchmark 和
vLLM benchmarks 列为同类工具；本研究仍逐个回到各项目源码，不把比较表本身当成架构证据。

## 参考实现观察

### GuideLLM：采纳 Profile/Strategy 与传输/协议分层

GuideLLM 的 `Profile` 负责连续产生一个或多个 `SchedulingStrategy`，并把前一轮结果反馈给
下一轮策略决策；`SchedulingStrategy` 则正式声明请求时间、完成通知、并发限制和跨进程
计时状态。这证明“一个负载场景如何展开成若干 trial”和“单个 trial 如何产生 admission
时序”可以是两层不同的抽象，而不必把 sweep、Poisson、并发 worker 和 stop 条件塞进一个
无类型 policy 对象。[Profile/Strategy 交接](https://github.com/vllm-project/guidellm/blob/0326efd44cd35e9a21e20cd88e09de5a677c973b/src/guidellm/benchmark/profiles/profile.py#L146-L209)
[SchedulingStrategy 契约](https://github.com/vllm-project/guidellm/blob/0326efd44cd35e9a21e20cd88e09de5a677c973b/src/guidellm/scheduler/strategies.py#L51-L256)

其 OpenAI backend 负责 HTTP client、stream 生命周期和逐行读取，`OpenAIRequestHandler`
负责请求格式、流式/非流式协议解释、完成判定和响应校验。这一边界支持本项目把公共
HTTP/Duplex runtime 与具体 OpenAI JSON、`[DONE]`、usage、continuation 语义分开。
[HTTP 流生命周期](https://github.com/vllm-project/guidellm/blob/0326efd44cd35e9a21e20cd88e09de5a677c973b/src/guidellm/backends/openai/http.py#L318-L403)
[RequestHandler 协议](https://github.com/vllm-project/guidellm/blob/0326efd44cd35e9a21e20cd88e09de5a677c973b/src/guidellm/backends/openai/request_handlers.py#L58-L181)

采纳：

- Scheduler Plugin 组合类型化的 profile、资源限制、admission、gate 和 turn strategy；
- 公共 Scheduler Host 拥有 worker、ready queue、绝对时间等待、drain 和取消；
- 公共 Executor runtime 拥有连接、发送、反压、原始字节接收时刻和资源关闭；
- 协议 Plugin 拥有 body/header、JSON/SSE 内容、完成信号和 continuation。

拒绝：

- GuideLLM 同一个 profile 名称分别注册 `ProfileArgs` 和 `Profile` 实现，形成两套必须同步的
  registry；本项目只保留一个 `PluginSpec(settings_parser, factory)`。
  [Args 注册](https://github.com/vllm-project/guidellm/blob/0326efd44cd35e9a21e20cd88e09de5a677c973b/src/guidellm/schemas/benchmark/profiles/synchronous.py#L12-L19)
  [实现注册](https://github.com/vllm-project/guidellm/blob/0326efd44cd35e9a21e20cd88e09de5a677c973b/src/guidellm/benchmark/profiles/synchronous.py#L23-L42)
- 不采用其 Profile 通过 `getattr` 读取前轮 benchmark 私有状态的做法；跨 trial 反馈必须是
  `TrialFact`、`ComparisonPoint` 等正式事实。
- 不照搬其把协议处理后的 token iteration 计时留在 HTTP 循环中的边界；本项目原始 bytes
  接收时刻必须早于协议解析，TTFT/ITL/TPOT/E2E 不包含解析、Hook 或持久化延迟。

### EvalScope：采纳插件自有配置 schema，但拒绝全局 Arguments

EvalScope 的 dataset plugin 通过类级 `args_schema` 声明自己的 Pydantic 配置，并在插件构造时
校验原始 `dataset_args`；中央参数层无需导入每种 dataset 的 schema。这直接支持“配置的
语义由实现所有，中央只负责选择、调用 parser 和冻结结果”。
[DatasetPluginBase.args_schema](https://github.com/modelscope/evalscope/blob/0e383e5fd2cf20882d14ac6ad3c8cd4e0a72bd95/evalscope/perf/plugin/datasets/base.py#L38-L72)

采纳：

- 每个 PluginSpec 同时提供 settings parser 与 factory；
- parser 拒绝未知字段并产出冻结配置；
- 八个 Stage 必须在创建 Run、数据库、网络 session 或临时正文资源前全部完成选择和校验；
- parser 的结果必须传给 factory，不能只做一次被丢弃的“校验”。

拒绝：

- 不把包含全局 benchmark 配置的 `Arguments` 交给插件；每个插件只获得本阶段冻结配置和
  最小 Context；
- 不允许插件在构造过程中回写全局参数，也不允许其他 Stage 按字符串键解释其设置；
- 不把 registry lookup、配置归一化和资源创建重新集中进一个中央 Factory。

### inference-perf：采纳绝对单调时间表与可观测 schedule delay

inference-perf 的 load timer 生成单调时钟域中的绝对请求时间：constant/Poisson 模式累计
interval，trace replay 则把 trace offset 加到统一起点。worker 收到 `request_time` 后用
`request_time - perf_counter()` 计算剩余等待，并把 `scheduled_time` 继续传入请求生命周期
记录。这使“计划到达时间”和“实际开始时间”的差可被观察，而不会把调度抖动静默吞掉。
[LoadTimer](https://github.com/kubernetes-sigs/inference-perf/blob/983fdef3161671d32d8364fb618dd9f4280b5266/inference_perf/loadgen/load_timer.py#L31-L94)
[按绝对 request_time 等待](https://github.com/kubernetes-sigs/inference-perf/blob/983fdef3161671d32d8364fb618dd9f4280b5266/inference_perf/loadgen/load_generator.py#L238-L300)
[RequestLifecycleMetric.scheduled_time](https://github.com/kubernetes-sigs/inference-perf/blob/983fdef3161671d32d8364fb618dd9f4280b5266/inference_perf/apis/base.py#L62-L80)

采纳：

- 公共 `RequestSchedule` 产生绝对 monotonic deadlines；落后时立即 dispatch，不把 event-loop
  抖动继续累计到下一间隔；
- `TrialSchedulingFact` 明确保存 offered、admitted、completed、drain、demand exhaustion
  和 termination reason；
- Metrics 消费正式的调度事实，而不是重新解释 Scheduler 配置字典。

拒绝：

- 不复制其多进程 worker、共享计数器和 session 单例结构；这些是该工具的部署选择，不是
  Scheduler Plugin 契约；
- 不采用其 runtime 中以 `hasattr/getattr` 发现 trace replay 特性的方式；本项目使用明确的
  admission/turn 接口和值对象；
- 不采用全量 lifecycle JSON 作为本项目的第二权威结果；每个 Run 仍以一个 SQLite 数据库
  为唯一权威持久化结果。

### AISBench：采纳累计 deadline 思路，不复制 TokenProducer

AISBench 先生成 fixed/gamma interval，再转成累计 delay，并以 `perf_counter()` 的已用时间
计算本次剩余 sleep。这与 inference-perf 一样，提供了“围绕统一单调时钟锚点调度”的可验证
模式。[累计 delay 生成](https://github.com/AISBench/benchmark/blob/0317fdeec7d0fe186657e9d843cb4a6a860731ca/ais_bench/benchmark/tasks/utils.py#L456-L538)
[基于单调时钟计算剩余等待](https://github.com/AISBench/benchmark/blob/0317fdeec7d0fe186657e9d843cb4a6a860731ca/ais_bench/benchmark/tasks/utils.py#L648-L658)

采纳的是“累计目标时间减当前单调时间”的原则，以及 fixed/gamma/trace 都可以归一成同一种
schedule primitive。

拒绝把 `TokenProducer`、跨进程 semaphore、pressure-mode 特例或其具体起点偏移原样搬入
本项目。Host 应提供一套经过独立测试的 `RequestSchedule`；Plugin 只选择或组合负载模型，
不能同时拥有 admission、worker 生命周期和测量事实。

### vLLM：采纳强类型交接对象，不复制 engine 领域模型

本地 `/Users/zcw/Desktop/workspace/vllm-main` 没有 `.git`，因此本节只记录源码快照：

- `vllm/benchmarks/lib/endpoint_request_func.py` SHA-256
  `e9ab4df19c5d89e1b73f116b4e21f2cc6c7da077266367c4b1b2bd7e015fda59`；
- `vllm/v1/engine/__init__.py` SHA-256
  `2a6bcab7625959bff6b2554a0e794e56a477ab5c774c995a89df06dfaa02f77c`；
- `vllm/v1/core/sched/output.py` SHA-256
  `51643386fab3a56b7747aa784ad657833966ebe823acee1f37222e33c1e5696a`。

快照中的 benchmark 用 `RequestFuncInput`、`RequestFuncOutput` 和 `RequestFunc` Protocol 明确
请求函数的输入输出；engine core 则用 `msgspec.Struct` 的 `EngineCoreOutput(s)` 传递请求 ID、
新增 token、完成原因和事件。Scheduler 到 worker 也使用字段明确的 `SchedulerOutput`，区分
首次调度、cached request diff、finished IDs 和资源元数据。官方主分支的同名文件仅作路径
导航，不用于证明本地快照 commit：
[benchmark request DTO](https://github.com/vllm-project/vllm/blob/main/vllm/benchmarks/lib/endpoint_request_func.py#L66-L108)
[EngineCoreOutput](https://github.com/vllm-project/vllm/blob/main/vllm/v1/engine/__init__.py#L184-L249)
[SchedulerOutput](https://github.com/vllm-project/vllm/blob/main/vllm/v1/core/sched/output.py#L193-L286)

采纳：

- Executor 边界正式化 `ExecutorTrial`、`AttemptInput`、`PreparedAttempt` 和 `AttemptResult`；
- Scheduler、runtime、Metrics 之间传冻结 snapshot，不直接共享可变 Turn；
- 高频内部交接对象可以为效率选合适的 typed representation，但字段语义必须先稳定。

拒绝：

- 不引入 vLLM 的 Request、engine、KV cache 或 worker 领域模型；本项目领域层级仍是
  `Run -> Trial -> Session -> Turn`，Attempt 是执行事实而不是新层级；
- 不因 vLLM 使用高性能结构体就把通用 Stage 泛化成 `Stage[I, O]`；八个 Stage 的变化轴
  不同，应保持八套窄而深的接口。

### genai-bench：把纵向扩散作为明确反例

genai-bench 的官方开发说明要求新增 model provider 同时增加 auth、User、
`UnifiedAuthFactory`、CLI validation 和测试；新增 task 又要改 protocol、sampler、User 的
`supported_tasks`、实现方法、测试和文档。源码中的统一 auth/storage factory 继续用
provider 字符串的 `if/elif` 分支选择具体类。这是“名义上有扩展类，真实扩展接口仍散落在
中央选择器和调用方”的典型纵向改动。
[Adding New Features](https://github.com/sgl-project/genai-bench/blob/7fd04d8c53b1df20450019fb7eedec0c4caec24f/docs/developer-guide/adding-new-features.md#L5-L125)
[UnifiedAuthFactory](https://github.com/sgl-project/genai-bench/blob/7fd04d8c53b1df20450019fb7eedec0c4caec24f/genai_bench/auth/unified_factory.py#L28-L169)

拒绝：

- 不让 CLI、Coordinator、Factory 或其他插件枚举具体实现名；
- 不让一个新协议同时要求修改中央 request factory、用户模拟器、指标和 exporter；
- 不用动态扫描修补问题，而用单一显式 catalog 加 `PluginSpec(settings_parser, factory)`；
- catalog 的一行导入只声明“实现可用”，配置中的名称才选择“本次运行使用哪个实现”。

### llmperf：拒绝协议、传输、计时、指标与全量结果混合

llmperf 的 OpenAI client 在一个 `llm_request` 中同时构造 body、读取环境凭据、执行同步
HTTP、切 SSE、解析 JSON、计算 TTFT/ITL/E2E、计 token 并返回指标字典。benchmark 又把
所有 completed request 保存在 list 中，结束后构造 DataFrame 聚合，再分别写 summary JSON
和 individual responses JSON。[混合的 OpenAI 请求路径](https://github.com/ray-project/llmperf/blob/f1d6bed47e4501b0e371082b41601b59ab55269f/src/llmperf/ray_clients/openai_chat_completions_client.py#L16-L125)
[全量结果与结束后聚合/写出](https://github.com/ray-project/llmperf/blob/f1d6bed47e4501b0e371082b41601b59ab55269f/token_benchmark_ray.py#L71-L365)

拒绝：

- Executor Plugin 不拥有 socket、公共计时边界、重试、Metrics 或 Saver；
- SSE event 数不等于 token 数，无法观测的指标不能用零值或 event count 伪造；
- 不把所有请求结果保留到内存后再聚合；Metrics/Saver 使用有界队列、单 owner writer 和
  增量发布；
- 不生成与 SQLite 并列的 summary/raw JSON 事实。Exporter 只能从 ResultReader 派生
  artifact，不能建立第二套公式或事实来源。

### ollama-benchmark：只把它当轻量功能脚本，不当测量架构

ollama-benchmark 串行调用 `ollama run --verbose`，从 stderr 的展示文本中按子串和固定切片
提取 `eval rate`，把均值放入内存字典并写日志。它适合快速人工比较，但没有可复用的
admission、attempt、失败事实、计时边界或持久化合同。
[run_benchmark](https://github.com/aidatatools/ollama-benchmark/blob/f9a5edb6554be2d425d6b16f7b740c1524d062a0/llm_benchmark/run_benchmark.py#L43-L118)

拒绝：

- 不从 CLI 展示文本反向解析权威测量事实；
- 不把日志、console output 或进程 stderr 当结果 schema；
- 不用单体脚本的简短代码量替代清晰的生命周期、取消和部分结果语义。

## 对八个 Stage 的直接约束

| Stage | 从参考实现得到的边界 | 本项目 Host 必须固定的部分 |
| --- | --- | --- |
| Loader | EvalScope 证明实现可以拥有源相关 schema；中央无需理解每种数据源。 | raw schema 一致性、保留列、全局 `source_order`、单次消费、逐 batch 线程边界、取消和 close。 |
| Normalization | vLLM 的 typed DTO 支持在边界显式表达数据，而不是传任意 dict。 | Draft/TokenPlan 校验、ID、BlobStore、tokenizer、canonical normalized schema 和 batch 线程边界。 |
| Selector | 不把查询字符串或插件私有列泄露给下游。 | row indices 的范围/唯一性、Session 完整性、ordinal、counts 和 selected schema。 |
| Executor | GuideLLM 的 HTTP/Handler 分层与 vLLM typed handoff 可组合。 | `AttemptInput -> PreparedAttempt -> AttemptResult`、原始 bytes 时间戳、exactly-once release、runtime/session close。 |
| Scheduler | GuideLLM Profile/Strategy 与 inference-perf/AISBench absolute schedule 相互印证。 | `TrialPlan`、ready/active 上限、rate/concurrency gate、worker、retry、stop/drain、调度事实。 |
| Metrics | inference-perf 的 scheduled/start 分离说明调度事实必须正式传递；llmperf 说明不可在客户端函数内临时算完。 | 冻结事实、8192 队列、单 owner、批量、身份校验、公式/窗口和结果发布。 |
| Saver | llmperf 的全量 list 和并行 JSON 说明结果所有权必须单一。 | immutable records、8192 队列、单 writer、事务、flush/finalize/close、过载失败和部分结果。 |
| Exporter | 报告必须是存储事实的派生视图，而不是重算或读取可变运行对象。 | ResultReader 读取、artifact 登记和生命周期事件；未知指标与 comparison axis 的通用展示路径。 |

## 受控纵向改动判据

以下变化可以、也必须形成纵向改动：

1. 新的领域事实或身份关系，例如 Attempt 的归属规则；
2. Run/Trial/Session/Turn 的状态机、取消或 partial-result 语义改变；
3. 新的测量时点，或 TTFT/ITL/TPOT/E2E 等公式、单位、窗口、分母改变；
4. 新语义必须由 Metrics/ResultReader 解释，因此需要进入 `TrialFact` 或其他正式事实；
5. 权威 SQLite schema 因上述事实发生不兼容变化。

以下变化不应形成纵向改动：

1. 新数据源格式、新归一化映射或新选择算法；
2. 新 OpenAI-compatible endpoint 或协议方言，但不改变公共接收时间定义；
3. 新 closed/open-loop 负载组合，但不增加 Metrics 必须解释的语义；
4. 新指标 backend 使用既有 MeasurementFact 和窗口；
5. 新存储 backend 或 exporter 使用既有 immutable records / ResultReader 视图。

如果第二组变化仍要求修改 Coordinator、无关 Stage、schema 或通用 exporter，优先判定为契约
泄漏，而不是“这个功能天然需要改很多文件”。

## 本轮明确不做

- 不增加 entry point、自动扫描、class path、fallback 或第二套 Args registry；
- 不新增外部插件安装机制、Web/TUI、分布式执行、新负载模型或新指标公式；
- 不把参考项目的大型框架、进程模型或全量配置对象搬入；
- 不为降低核心行数把共享生命周期/测量代码藏进具体插件；
- 不用兼容 wrapper、migration 或双接口过渡；旧接口在对应阶段完成替换后直接删除。

因此，本轮实现的成功标准不是“接口文件看起来更少”，而是新增一个同契约插件时，核心
Host、其他插件、测量合同和结果 schema 均不需要知道它的名字或私有配置键。
