# perf-benchmark Agent 指南

## 项目使命

构建并维护一个小型、流式的 LLM 性能测试内核，保证请求计时准确、内存有界、各阶段可替换，并且只产生一个持久化的 SQLite 结果文件。

优先设计接口窄、能力深的模块。主执行路径必须明确且易于追踪。

## 不可违背的决策

- 不保留向后兼容。删除废弃的 API、路径、配置、别名、fallback 和 migration 代码。
- 采用满足当前需求的最简单完整实现，不增加预防性抽象。
- 核心生产源码物理行数必须 ≤6,000，包含空行、注释、docstring 和手写 SQL。纳入 app/core/pipeline/runtime/hooks、入口、Plugin 注册与公共辅助；排除具体 Plugin 实现目录、dataset_tools、测试、示例与基准脚本。新增公共能力计入核心，不通过压缩排版或移动公共代码规避检查。统计门槛在 tests/core/test_code_size.py。
- 领域实体只有 `Run -> Trial -> Session -> Turn`。
- 添加依赖或自行实现功能前，优先使用项目中已有且持续维护的库。
- 不生成 JSON snapshot、Turn JSONL 或用户可见的 DuckDB artifact。
- SQLite 是持久化结果存储；DuckDB 和 PyArrow 仅作为内部流处理与聚合基础设施。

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
  saver.open + metrics.bind(publish_results=saver.write_results)
  每个 Trial：executor.create_runtime

执行：
  scheduler -> SessionRunner -> runtime -> metrics -> saver

收尾：
  metrics.finalize -> saver.finalize -> exporter
```

## 核心模块所有权

### Coordinator

- 解析配置中的 Stage Plugin。
- 管理 Run 和 Stage 的生命周期转换。
- 组装流式输入和执行资源。
- 完成 metrics、saver、exporter、hooks 和 Run 状态的收尾。
- 使用结构化清理机制，确保每个资源只关闭一次。

### PreparedCorpus

- 组装 `DatasetSource`、normalization、selector、selected metadata 和 sealed BlobStore。
- 区分 normalized 与 selected Arrow schema，并在 preparation 结束后释放未选择 metadata。
- 每个 Trial 开始前全量创建轻量 Session/Turn，再提供 `SessionStream` 和 mmap-backed payload view；接受 O(N) 对象内存。
- 统一清理 preparation 的临时正文资源。

### ExecutionEngine / SessionRunner

- 统一管理 runtime prepare、Turn 执行、取消、metrics 记录、增量持久化和 runtime close。
- 同一个 Session 中的 Turn 必须串行执行。
- Scheduler 通过 TurnControl.send/retry/cancel 和 next_turn 决定后续操作。未执行 Turn 保持 pending，不持久化为失败请求。
- Attempt 是 (turn_id, attempt_no) 标识的执行事实；最终 Attempt 决定 Turn 主指标，所有 Attempt 独立记录。预期场景结果不改写请求事实。
- 在并发执行时安全聚合 Session 和 Trial 的终态。

### Scheduler Plugin

- 管理 admission、排序、并发、worker 和有界预取。
- 调度入口与 `TrialController` 交互；每个打开的 Trial 提供可重放的 `SessionStream` 和 `SessionRunner`。默认 SessionScheduler 模板通过 TurnControl 操作当前 Turn，可重载准入、重试、场景计划和后续 Turn 决策。
- 可以创建一个 Trial，或创建严格串行执行的多个 sweep Trial。
- 不得访问 runtime、metrics collector 或 result sink 的内部实现。

## Stage Plugin 规则

- 一个 Stage Plugin 完整替换一个 Stage 的能力。
- Plugin 接口定义在 `perf_benchmark/pipeline/contracts.py`。
- Plugin 实现在 `perf_benchmark/plugins/<stage>/<plugin>/` 下。
- Plugin 表示 Stage 的具体能力实现，不区分内置、外部或第三方来源。
- Plugin 使用 `from perf_benchmark.plugins import register_plugin` 和 `@register_plugin(stage=..., name=..., description=...)` 登记类或无参工厂；新增实现必须在 `perf_benchmark/plugins/__init__.py` 的 `create_registry()` 中显式导入，不使用自动扫描、entrypoint、module 或 manifest 发现机制。
- 默认目录只保存定义；`create_registry()` 返回独立字典副本，Coordinator 按配置创建 Plugin。测试替换使用注入的独立 `StageRegistry`，不修改默认目录。
- Stage 元数据属于 `PluginSpec`，不要在 Plugin 实例中重复定义名称、版本等属性。
- 协议请求构造和响应解析保留在 Executor Plugin 内；HTTP/Duplex 公共模板拥有准备任务、传输、计时、解码 worker 和资源释放。
- 新增或修改协议、调度或 Hook 时阅读 docs/plugin-runtime.md，其中定义必需入口、取消恢复和扩展契约。
- retry、并发、速率和 admission 策略必须放在 Scheduler Plugin 或其私有策略内。
- 不要将内部辅助函数暴露为公共生命周期事件。

## Hook 规则

Hook 是可选扩展，不是 Stage 实现。只有显式的 inline Interceptor Event 可以修改数据流。

- 具体 Hook 放在 `perf_benchmark/hooks/`；契约、注册和加载集中在 `pipeline/hooks.py`，事件分发与后台 worker 放在 `runtime/events.py`。
- `run.before_start` 只允许修改 name 和 metadata。
- `trial.before_start` 只允许修改 name 和 metadata，不允许修改 parameters。
- `session.before_start` 只允许修改 metadata。
- `turn.before_execute` 只允许修改 metadata。
- `request.before_send` 只允许修改 URL、headers 和不含 messages 的小型 parameters。
- ID、parent ID、ordinal、status、measurements、并发和取消决策始终由底座或 Stage Plugin 管理。
- Fact Hook 通过后台 worker 观察不可变 snapshot。
- Background Hook 失败只记录日志和计数，不改变 Run 状态。
- 高频 Fact 队列可以丢弃 Hook 观察事件，但核心 MeasurementFact 绝不能丢失。
- 全局 logging 是固定内核基础设施，不是 Hook。
- Hook 不得控制调度、retry、取消、持久化或指标公式。

## 流式处理与性能规则

- Stage 边界使用 `pyarrow.RecordBatch`；允许 Selector 全量物化不含正文的轻量 metadata。
- Loader 只负责加载 raw Arrow batch 和追加稳定 `source_order`，不理解 Session、Turn、created 或排序。
- Loader 只配置 `batch_rows`；同步 Reader 每次通过一次 `asyncio.to_thread` 拉取一个 batch，不增加预取队列或字节预算拆批。
- Normalization 每次在线程中处理一个 batch，逐条序列化正文并直接追加到一次性 Run BlobStore。
- Normalization 定义 `session_id`、`turn_order_key` 和 `created_at`；Selector 执行排序、过滤、limit 和最终 ordinal。
- Normalized/Selected Arrow schema 只保存类型化 `PayloadRef` 与 metadata，不复制正文。
- PreparedCorpus 持有 sealed BlobStore 和 selected metadata，并为每个 Trial 重放 Session；不使用 ReplayStore。
- Executor 将 BlobStore 的 read-only mmap slice 直接放入 `PreparedBody.segments`，请求发送服从 HTTP socket 反压。
- Scheduler 只保留容量等于并发数的 ready window；不得增加更前置的正文预取层或每请求读取队列。
- 接受 metadata 内存随 Turn 数线性增长，以及 active C 加 ready C 的约 `2 × C × request body` 发送工作集。
- Live continuation 只保存在当前 SessionRunner 私有内存，Session 结束立即释放；Turn 不保存 response PayloadRef。
- 取消时只持久化已 admitted/active 的部分结果，不把预建但未执行的对象写成失败记录。
- 禁止在 asyncio event-loop 线程中同步执行 DuckDB 或 SQLite 操作。
- Metrics 与 Saver 的输入队列各固定为 8,192 条记录，按实际记录计数，不读取 Scheduler 配置；每批最多 100 条，首条到达后最多等待 100 ms 组批。
- 数据库 writer 必须由单线程独占；SQLite 每批提交事务。`flush()` 等待排队、处理和结果转交；Saver 的 flush 还确认提交完成。
- 队列过载或 writer 故障必须使 Run 失败，保留已提交结果，不丢弃核心事实后继续声称成功。
- HTTP 接收时间戳必须在字节到达时记录，早于 JSON/SSE 解析和 Hook 分发。
- 正文只允许在临时 BlobStore 或当前 live Session 私有内存中存在；领域对象、Hook、日志和 SQLite 禁止保存正文。
- TTFT、ITL、TPOT 和 E2E 不得包含协议解析、Hook 或数据库延迟。
- 全局日志必须通过后台线程异步输出，不得在 event loop 中格式化、写流或 flush。
- SSE chunk、occupancy 等高频性能事件不得逐条写全局日志；没有订阅 Hook 时必须走无 Event 分配的快速路径。
- Run 结束后必须等待已入队日志完整输出，但日志 flush 不得进入请求测量区间。

## 指标与结果

- Runtime 和 transport 返回 AttemptResult 事实，不修改 Turn.measurements；Engine 收口状态，Metrics 负责公式和聚合语义。
- SQLite schema 4 / standard-window-v3 独立保存 Attempt、Turn 和场景判定；旧文件立即拒绝。
- Turn/Session 终态事实由 Metrics 在运行中批量计算，通过 `publish_results(ComputedResultBatch)` 直接发布给 Saver；Engine 只保存 Session 启动状态，不生成终态指标。
- 原始 response samples 在批内派生后释放；Trial 收尾仅聚合窗口与汇总，不重建 Turn 结果。结果转交复用 writer 的异步消费循环，不增加第三条队列。
- StageContext 只提供本 Stage settings、事件、取消、正文访问和基础标识，不暴露 RunContext/config；Sweep 的 `expected_repetitions` 属于 Trial 参数。
- Run 级别的分布指标和时间加权指标通过 DuckDB 完成最终计算。
- 无法观测的指标必须保留在指标目录中，并明确记录 availability 和 reason。
- 不得静默修改指标定义、单位、权重或 measured duration 边界。
- `ResultReader` 是 Exporter 的读取边界。Exporter 不得读取内存中可变的 Run metrics。
- SQLite 数据库是唯一用户 artifact，不得保存凭据、鉴权 Header 或原始 SSE chunk。
- SQLite schema 不兼容时立即失败，不执行 migration。

## 仓库结构

```text
perf_benchmark/
  app/          CLI 和应用入口
  core/         领域模型、生命周期、日志和错误
  hooks/        具体 Hook 实现
  pipeline/     契约、Coordinator、Context 和流式输入
  plugins/      按 Stage 组织的 Plugin 实现和显式能力注册表
  runtime/      取消、执行引擎、transport/runtime 支持
tests/
  <stage>/      各 Stage Plugin 的独立测试
  core/         领域模型和生命周期行为测试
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
- 取消时保留部分结果。
- 移动或替换接口时，不添加兼容 wrapper。
- 除非用户明确要求，否则不要 commit、push、重写历史或删除分支。

## 验证

普通修改执行：

```bash
uv lock --check
uv run pytest
```

修改涉及真实 OpenAI-compatible 执行路径时，仅在模型服务和数据集前置条件可用的情况下执行显式启用的真实 E2E：

```bash
PERF_BENCHMARK_REAL_E2E=1 uv run pytest
```

只有相关行为测试通过、没有 warning，并且不存在废弃接口或路径残留时，修改才算完成。
