# perf-benchmark Agent 指南

## 项目使命

构建高性能、测试结果准确、扩展性好的 LLM 性能测试工具。三个一级目标是：

- **工具本身高性能**：降低压测客户端的 CPU、内存和调度开销，减少工具对被测结果的干扰；高并发与大数据集下的能力必须通过实际测量验证。
- **测试结果准确**：请求事实、计时边界、指标公式、聚合窗口和统计分母可追溯；区分实测、估算和不可观测数据，保留失败、取消与重试事实。
- **扩展性好**：通过 Stage Plugin 完整替换阶段能力，通过 Hook 进行受控拦截和观察；扩展复用公共执行与资源管理能力，保持职责独立。

精简内核、流式处理、有界队列和 SQLite 结果存储是实现这些目标的工程手段。产品能力覆盖负载准备、压测执行、统计分析与结果比较，并通过 Plugin、Hook 和应用层逐步补齐数据集兼容、压测模型、协议、统计指标、可观测性、报告及 Web/TUI。描述能力时明确区分已有实现与演进方向。

设计变更同时评估性能、测量准确性和扩展边界；出现冲突时先保证测试结果准确。优先设计接口窄、能力深的模块，保持主执行路径明确且易于追踪。

## 能力扩展边界

- 数据集兼容由 Loader / Normalization / Selector Plugin 承担；协议适配由 Executor Plugin 承担；压测模型、速率、准入、并发与重试由 Scheduler Plugin 承担。
- 指标公式、统计窗口与聚合由 Metrics Plugin 承担；结果持久化与读取由 Saver / ResultReader 承担；结果展示与报告由 Exporter 承担。
- 可观测性、诊断和外部集成通过 Hook 扩展，遵守下文的观察与拦截边界。
- 已有 `dataset stats/generate/compare` 是独立离线入口，实现在 `perf_benchmark/corpus/`，复用 Loader、Normalization、公共 tokenizer 和 ResultReader，不增加压测 Stage。修改离线负载能力时阅读 `docs/offline-workloads.md`。
- Web/TUI 属于应用层演进方向，复用运行入口、受控事件和 ResultReader 结果视图；展示与交互处理不得阻塞请求收发和计时路径，也不得依赖 runtime 或可变领域对象的内部状态。

## 设计与实现约束

- 不保留向后兼容。删除废弃的 API、路径、配置、别名、fallback 和 migration 代码。
- 采用满足当前需求的最简单完整实现，不增加预防性抽象。
- 新增能力先完成最小端到端闭环，再逐步扩展；保持已有可运行路径。架构采用长期可维护的责任边界，不为尚未实现的能力预建框架。
- 核心按职责统计：领域模型与事实、Stage 契约和注册、公共 Host、执行/调度、测量、资源生命周期、可靠结果交接均计入，主要位于 core/pipeline/runtime；目录位置不改变公共能力归属。具体 Plugin/Hook、CLI 与展示应用、离线 corpus、具体外部集成分别统计，不计入核心。
- 核心 Python、Rust、手写 SQL 合计 11,000 物理行软限制，包含空行、注释和 docstring。超出时只报告提示，不阻断 CI，也不产生 Python warning。新增未分类文件/目录默认计入核心；排除项须说明职责。禁止压缩排版或移动公共代码规避检查。调整分类或新增公共能力时阅读 docs/code-size.md；规则、分组总量及相对 HEAD 增量由 tests/core/test_code_size.py 校验。
- 领域层级固定为 `Run -> Trial -> Session -> Turn`；Attempt、测量事实和场景判定不增加领域层级。
- 添加依赖或自行实现功能前，优先使用项目中已有且持续维护的库。
- 设计新能力前先查看成熟工具对同类问题的解决方式，结合本项目的测量语义和扩展契约取舍。
- 每次 Run 运行期以一个 SQLite 可靠提交正式结果；全部收尾写入及 writer 关闭后，SQLite Saver 将同源事实校验封存为 Parquet。SQLite 与完整请求 details 从 Run.finished_at 起保留七天，summary 永久且独立可读。报告从 ResultReader 派生，不建立另一套结果事实或公式，不生成并行 Run JSON、Turn JSONL 或用户可见 DuckDB 数据库。修改封存、读取路由或清理时阅读 docs/tiered-result-storage-design-2026-09-30.md。
- 离线命令生成的数据集、画像、manifest，以及内部 HF cache / 临时 BlobStore 不属于 Run 结果文件；其格式与生命周期由所属模块管理。DuckDB 和 PyArrow 用于内部处理与聚合，离线数据格式遵循 `docs/offline-workloads.md`。

## 稳定 Pipeline

八个 Stage Plugin 的职责如下：

```text
loader
-> normalization
-> selector
-> executor
-> scheduler
-> metrics
-> saver
-> exporter
```

运行时拓扑不是八次物化的 `Run -> Run` 处理：

```text
组装：
  loader -> normalization -> selector -> SessionStream
  SaverRuntime.create + MetricsRuntime.create(publish_results=saver.write_results)
  每个 Trial：executor.create_runtime

执行：
  scheduler -> SessionRunner -> runtime -> metrics -> saver

收尾：
  metrics.finalize -> saver.finalize -> exporter
```

## 核心模块所有权

### Coordinator

- 在创建 Run、Hook dispatcher、BlobStore 和外部资源前，选择并解析、冻结全部八个 Stage 配置，再统一创建 `StageBinding`。
- 管理 Run 和 Stage 的生命周期转换。
- 组装流式输入和执行资源。
- 完成 metrics、saver、exporter、hooks 和 Run 状态的收尾。
- 使用结构化清理机制，确保每个资源只关闭一次。

### PreparedCorpus

- 组装 `DatasetSource`、normalization、selector 和 sealed BlobStore，将 selected metadata 解码为不可变 Session/Turn plans。
- 区分 normalized 与 selected Arrow schema；选择后释放 normalized batches，plans 构造完成后释放 selected batches。
- 将 selected rows 解码为 O(N) 轻量不可变 plans；每个 Trial 的 `SessionStream` 按 Scheduler 消费进度从 plan 构造当前 Session/Turn，并提供 mmap-backed payload view。
- 统一清理 preparation 的临时正文资源。

### ExecutionEngine / SessionRunner

- 统一管理 runtime prepare、Turn 执行、取消、metrics 记录、增量持久化和 runtime close。
- 同一个 Session 中的 Turn 必须串行执行。
- Scheduler 通过 TurnControl.send/retry/cancel 和 next_turn 决定后续操作。未执行 Turn 保持 pending，不持久化为失败请求。
- Attempt 是 (turn_id, attempt_no) 标识的执行事实；最终 Attempt 决定 Turn 主指标，所有 Attempt 独立记录。预期场景结果不改写请求事实。
- 在并发执行时安全聚合 Session 和 Trial 的终态。

### Scheduler Plugin

- 组合 typed `TrialPlan`、负载模型和 Turn 决策；公共 `pipeline.scheduling` 管理绝对时间时钟、admission、并发、worker、retry、stop/drain 和有界预取。
- 调度入口与 `TrialController` 交互；每个打开的 Trial 提供可重放的 `SessionStream` 和 `SessionRunner`。`TurnStrategy` 只通过 `TurnControl.send/retry/cancel` 和 `next_turn` 操作当前 Turn。
- 可以创建一个 Trial，或创建严格串行执行的多个 comparison/repetition Trial。
- 不得访问 runtime、metrics collector 或 result sink 的内部实现。

## Stage Plugin 规则

- 一个 Stage Plugin 完整替换一个 Stage 的能力。
- Plugin 接口按 Stage 定义在 `perf_benchmark/pipeline/contracts/<stage>.py`，跨阶段事实定义在 `facts.py`，并由 `perf_benchmark.pipeline.contracts` 正式导出；不建立泛化的 `Stage[I, O]`。
- 每个 Stage 是 Host + Plugin 深模块：Host 固定该阶段的生命周期、测量、资源和数据不变量；Plugin 只替换业务策略。
- Metrics Plugin 在构造时接收解析设置并实现 `create_backend()`；公共 MetricsRuntime 接收冻结事实、管理批处理和结果发布，Backend 只计算指标与聚合。修改 Metrics 时阅读 `docs/plugin-runtime.md` 的计算接口。
- Plugin 实现在 `perf_benchmark/plugins/<stage>/<plugin>/` 下。
- Plugin 表示 Stage 的具体能力实现，不区分内置、外部或第三方来源。
- Plugin 使用 `from perf_benchmark.plugins import register_plugin` 和 `@register_plugin(stage=..., name=..., description=..., settings_parser=...)` 登记 class/factory。`settings_parser` 必须拒绝未知字段并返回类型化或规范化设置；Registry 深度冻结结果并把它传给 factory。新增实现必须在 `perf_benchmark/plugins/__init__.py` 的 `create_registry()` 中显式导入，不使用自动扫描、entry point、class path、module、manifest 或第二套 Args registry。
- 默认目录只保存包含 `settings_parser + factory` 的不可变 `PluginSpec`；`create_registry()` 返回独立字典副本，Coordinator 一次性创建八个不可变 `StageBinding`。测试替换使用注入的独立 `StageRegistry`，不修改默认目录。
- Stage 元数据属于 `PluginSpec`，不要在 Plugin 实例中重复定义名称、版本等属性。
- 协议请求构造和响应解析保留在 Executor Plugin 内；Python 公共请求层拥有正文准备与释放，Rust 公共 Host 拥有 HTTP 传输、计时、SSE framing、取消和资源释放。
- 新增或修改协议、调度或 Hook 时阅读 docs/plugin-runtime.md，其中定义必需入口、取消恢复和扩展契约。
- Scheduler Plugin 定义 retry、并发、速率和 admission 的策略与参数；绝对时间时钟、有界队列、gate、worker 和 drain 的通用执行机制复用 `pipeline.scheduling`，不得在具体 Plugin 之间复制。
- 不要将内部辅助函数暴露为公共生命周期事件。
- 核心不得导入具体 Plugin，具体 Plugin 不得相互导入；两个以上实现复用，或承载生命周期/测量不变量的代码迁入 `pipeline` 或 `runtime` 并计入核心行数。
- 同一公开契约下新增仓内实现，只修改插件目录、catalog 的一行显式导入、插件测试和可选示例。只有改变领域事实、生命周期状态机，或测量时间点、公式、单位、窗口、统计分母和 unavailable 语义时，才允许 contracts -> runtime -> metrics -> schema/reader 的受控纵向改动。

## Hook 规则

Hook 是可选扩展，不是 Stage 实现。仅 `run.before_start` 和 `trial.before_start` 可以 inline 拦截；其余事件只能后台观察。

- 具体 Hook 放在 `perf_benchmark/hooks/`；契约、注册和加载集中在 `pipeline/hooks.py`，事件分发与后台 worker 放在 `runtime/events.py`。
- `run.before_start` 只允许修改 name 和 metadata。
- `trial.before_start` 允许修改 name、metadata 和 request_parameters；请求参数保存到 Trial.parameters.request_parameters，在创建 Executor runtime 前完成校验和隔离。并发、重试等调度参数仍由 Scheduler 管理。
- Session/Turn metadata 在准备阶段由 Normalization / Selector Plugin 生成；请求 URL、headers 和参数由 Executor Plugin 构造，可读取当前 Turn、Attempt 和 Trial 请求参数。具体协议负责应用 Trial 请求参数并校验输出约定；执行期间 Hook 不修改这些数据。
- inline 权限按固定事件白名单校验，非法模式和未知事件配置启动时立即失败。
- ID、parent ID、ordinal、status、measurements、并发和取消决策始终由底座或 Stage Plugin 管理。
- Fact Hook 通过后台 worker 观察不可变 snapshot。
- Background Hook 失败只记录日志和计数，不改变 Run 状态。
- 后台 Hook 单次调用受 `hooks.timeout_seconds` 限制（默认 30 秒，有限数 >0，绑定可覆盖）。超时取消该次调用并记一次失败，不单独计数；worker 继续处理队列。未超时的 Hook 在 worker 取消时仍会跑完。Hook 若吞掉取消并继续运行，再等 1 秒固定宽限（不可配置）后放弃该次调用，仍只记一次失败。放弃的调用可能与同一 Hook 实例的下一次事件重叠。单个 worker 队列的最坏等待是队列长度 ×（timeout_seconds + 该宽限）；`close()` 对已退出 worker 逐个 drain，等待按 worker 相加。放弃的任务保留引用，不挡住事件循环关闭。宽限内取消调用方时，宽限结束后取消重新生效。inline 拦截不使用该超时。
- 高频 Fact 队列可以丢弃 Hook 观察事件，但核心 MeasurementFact 绝不能丢失。
- 全局 logging 是固定内核基础设施，不是 Hook。
- Hook 不得控制调度、retry、取消、持久化或指标公式。

## 流式处理与性能规则

- Loader / Normalization / Selector 的批数据边界使用 `pyarrow.RecordBatch`；执行侧使用 `SessionStream`、`AttemptInput` / `PreparedAttempt` / `AttemptResult` 和 `MeasurementFact`，结果发布使用 `ComputedResultBatch` / `ResultReader`，具体契约见 `pipeline/contracts/`。允许 Selector 全量物化不含正文的轻量 metadata。
- Loader 只负责加载 raw Arrow batch 和追加稳定 `source_order`，不理解 Session、Turn、created 或排序。
- Loader 的批读取粒度只由 `batch_rows` 控制；数据源、split 和 cache 等配置仍由 Loader Plugin 管理。同步 Reader 每次通过一次 `asyncio.to_thread` 拉取一个 batch，不增加预取队列或字节预算拆批。
- Normalization 每次在线程中处理一个 batch，逐条序列化正文并直接追加到一次性 Run BlobStore。
- Normalization 定义 `session_id`、`turn_order_key` 和 `created_at`；Selector 执行排序、过滤、limit 和最终 ordinal。
- Normalized/Selected Arrow schema 只保存类型化 `PayloadRef`、无正文画像与 metadata，不复制正文。
- PreparedCorpus 持有 sealed BlobStore 和不可变 plans，并为每个 Trial 重放 Session；不使用 ReplayStore。
- Executor 将 BlobStore 的 read-only mmap slice 直接放入 `PreparedBody.segments`，PyO3 导出缓冲与 Bytes owner 保持只读正文存活，HTTP 发送服从 socket 反压。五协议由进程内 Rust 扩展执行；取消时等待连接任务及正文引用释放后再释放 Python view；修改该边界时阅读 docs/plugin-runtime.md 的 Rust HTTP 执行契约。
- ExecutionEngine 独占 Attempt prepare/execute/release、Session/runtime close 和 continuation 生命周期，确保 release/close exactly once。
- Scheduler 只保留 `TrialPlan.resources.ready_capacity` 指定的有界 ready window；内置有并发上限的模式令其等于并发数，无并发上限的 open-loop 令其等于 pending request 上限。不得增加更前置的正文预取层或每请求读取队列。
- 接受 metadata 内存随 Turn 数线性增长；有并发上限 C 时，执行中及清理中最多 2C 个正文，加上最多 C 个 ready 正文，发送工作集约 `3 × C × request body`。
- Live continuation 只保存在当前 SessionRunner 私有内存，Session 结束立即释放；Turn 不保存实测 response PayloadRef，数据集提供的 recorded response 可通过 `recorded_response_payload_ref` 引用。
- 取消时只持久化已 admitted/active 的部分结果，不把预建但未执行的对象写成失败记录。
- 禁止在 asyncio event-loop 线程中同步执行 DuckDB 或 SQLite 操作。
- Metrics 与 Saver 的输入队列各固定为 8,192 条记录，按实际记录计数，不读取 Scheduler 配置；每批最多 100 条，首条到达后最多等待 100 ms 组批。
- 数据库 writer 必须由单线程独占；SQLite 每批提交事务。队列容量包含正在处理的记录；余量等待由完成、故障或关闭事件通知。`flush()` 等待排队、处理和结果转交；Saver 的 flush 还确认提交完成。
- 队列过载或 writer 故障必须使 Run 失败，保留已提交结果，不丢弃核心事实后继续声称成功。
- HTTP 接收时间戳在 transport 从客户端库取得原始 bytes 时立即记录，早于 JSON/SSE 解析和 Hook 分发；它表示应用读取时间，不声称是网卡或内核收包时间。
- 压测正文由临时 BlobStore、当前请求的准备/传输/解码资源及当前 live Session 私有内存按生命周期持有并释放；领域对象、Hook、日志和 SQLite 禁止保存正文。离线命令的正文处理与输出遵循其独立契约。
- TTFT、ITL、TPOT 和 E2E 不得包含协议解析、Hook 或数据库延迟。
- 全局日志必须通过后台线程异步输出，不得在 event loop 中格式化、写流或 flush。
- SSE chunk、occupancy 等高频性能事件不得逐条写全局日志；没有订阅 Hook 时必须走无 Event 分配的快速路径。
- Run 结束后必须等待已入队日志完整输出，但日志 flush 不得进入请求测量区间。

## 指标与结果

- Runtime 和 transport 返回 AttemptResult 事实，不修改 Turn.measurements；Engine 收口状态，Metrics 负责公式和聚合语义。
- `TrialPlan` 明确保存 `StopPlan`、`ResourceLimits`、`LoadProfile`、`ComparisonPoint` / `RepetitionPlan`、request parameters 和 metadata；`trial.before_start` 只生成允许变更 name、metadata 和 request parameters 的 `EffectiveTrial`。
- Trial 收尾生成 typed `TrialFact`，显式保存 load profile、resource limits、comparison/repetition、offered/admitted/completed、drain、demand exhaustion 和终止原因；Metrics、Saver、Exporter 不从 Scheduler 参数字典解释这些语义。
- SQLite 独立保存 typed Trial facts、Attempt、Turn、画像、分组统计及场景/诊断事实；schema 与 measurement contract 版本以 `perf_benchmark/plugins/saver/sqlite/schema.py` 为准，旧文件立即拒绝。
- 修改请求画像、分组统计或离线 HTML 报告时，阅读 `docs/request-analysis.md`，保持实测/估算/未知和最终 Turn/Attempt 的边界。
- 修改 Trace 传播、Observation 子进程、增量读取或运行中指标展示时，阅读 `docs/observation.md`。请求事实走 SQLite 可靠路径，Hook/IPC 只转交低频通知；关闭 Observation 时不加载可选 SDK。
- Attempt/Turn/Session 终态事实由公共 MetricsRuntime 隔离，Backend 返回按身份关联的指标，公共层组装 `ComputedResultBatch` 并发布给 Saver；Engine 只保存 Session 启动状态，不生成终态指标。
- Saver Plugin 在构造时接收解析设置并实现 `create_backend(RunRecord, SaverContext)`；公共 `SaverRuntime` 统一 snapshot、8192 队列、批处理、单 writer、事务、flush/finalize/close、过载失败和部分结果保留，Backend 只同步处理 immutable record batches。
- 原始 response samples 在批内派生后释放；Trial 收尾仅聚合窗口与汇总，不重建 Turn 结果。结果转交复用 writer 的异步消费循环，不增加第三条队列。
- 不存在通用 `StageContext`。八个 Stage 各自只接收包含必需服务的冻结窄 Context；Plugin settings 在构造时注入，Context 不携带 settings；`RunContext` 不保存供任意 Stage 读取的原始 Run config。
- Run 级别的分布指标和时间加权指标通过 DuckDB 完成最终计算。
- 无法观测的指标必须保留在指标目录中，并明确记录 availability 和 reason。
- SSE chunk / 输出事件不等同于 token；非流式响应的 TTFT、TPOT、ITL、prefill/decode throughput 标记为 `non_streaming_response`，非文本输出遵循 `non_text_output` 契约，不用事件数或零值伪造 token 指标。详细计时与窗口语义见 `docs/architecture.md` 和 `docs/plugin-runtime.md`。
- 不得静默修改指标定义、单位、权重或 measured duration 边界。
- `ResultReader` 是 Exporter 的读取边界，提供通用 Run/Trial/Metric/Comparison 视图和 `comparison_points(run_id)`；不增加 sweep 或 `max_concurrency` 专用查询。Exporter 不得读取内存中可变的 Run metrics，必须返回 `ExportResult`，由 Host 统一登记 artifact 和发送生命周期事件。
- SQLite 及派生结果不得保存凭据、鉴权 Header 或原始 SSE chunk。
- SQLite schema 不兼容时立即失败，不执行 migration。

## 仓库结构

```text
perf_benchmark/
  app/          CLI 和应用入口
  core/         领域模型、生命周期、日志和错误
  corpus/       离线负载分析、生成和比较
  hooks/        具体 Hook 实现
  pipeline/     契约、Coordinator、Context 和流式输入
  plugins/      按 Stage 组织的 Plugin 实现和显式能力注册表
  runtime/      取消、执行引擎、transport/runtime 支持
tests/
  <stage>/      各 Stage Plugin 的独立测试
  core/         领域模型和生命周期行为测试
  corpus/       离线负载工具行为测试
  pipeline/     Coordinator 和流式边界测试
  runtime/      执行、transport、取消和 writer 测试
  e2e/          基于 examples 的端到端测试
examples/       可执行配置和 fixture
```

## 修改纪律

- 契约、实现、配置示例和行为测试必须同步更新。
- 每个 Stage Plugin 使用该阶段的 mock 输入进行独立测试。
- Scheduler Plugin 使用 mock `SessionRunner` 测试，不得将 Scheduler 测试耦合到 HTTP 或数据库。
- Exporter 必须通过 `ResultReader` 测试，不得通过 `Run.metrics` 测试。
- 保持准确的 Stage 终态语义：每个 Stage 只能是 completed、failed 或 cancelled 之一。
- 性能变更以相同负载、相同测量口径的对照结果验收；涉及收流热路径或并发能力时检查客户端开销和尾延迟，不以放宽门槛、删减事实或单次最好结果证明优化。
- 取消时保留部分结果。
- 移动或替换接口时，不添加兼容 wrapper。
- 除非用户明确要求，否则不要 commit、push、重写历史或删除分支。

## 验证

### 实时性能校准的触发与停止

- 日常功能验证保持实时性能验收默认关闭；请求完整性、计时公式、取消和资源释放检查照常执行。收流热路径或并发能力变更仍须相应性能验收，缺少合适环境时明确记为未验收。
- 遇到 C1000 本机校准超标，先读 `docs/c1000-latency-issue-2026-10-21.md` 的门槛评估与已有独立对照。无相关行为变更或新证据时，复用已有结论，不为无关任务重跑校准或延续本机内核排查。
- 明确要求性能验收时，默认执行一次完整现有验收入口，预先固定轮数并保存全部报告和错误。失败后先交付失败结论；只有新的可证伪假设需要验证时才增加对应的对照，不重跑到通过。用户明确要求持续定位时按指定范围继续。
- 严格性能验收使用固定、空闲的目标压测机及同条件版本对照；开发机偶发超标不自动证明代码回归，也不改记为环境导致或性能通过。当前 C1000 问题不作为无关功能工作的阻塞项，原门槛、正式指标与未解决状态保留。执行和留档方式见 `benchmarks/README.md`。

普通修改执行：

```bash
uv lock --check
uv run pytest
```

修改涉及真实 OpenAI-compatible 执行路径时，仅在模型服务和数据集前置条件可用的情况下执行显式启用的真实 E2E：

```bash
PERF_BENCHMARK_REAL_E2E=1 uv run pytest
```

修改 Executor 或公共请求准备/原生扩展生命周期时，执行 `uv run pytest --cov --cov-config=tests/executor/coverage.ini`；Python 执行链语句与分支综合覆盖率不得低于 90%，不得通过排除生产文件或错误分支达标。

修改 Rust 执行扩展时，另外在 `perf_benchmark/` 下执行 `cargo test --workspace --locked`、`cargo test --workspace --release --locked`、`cargo fmt --all --check` 和 `cargo clippy --workspace --all-targets --locked -- -D warnings`。

只有相关行为测试通过、没有 warning，并且不存在废弃接口或路径残留时，修改才算完成。
