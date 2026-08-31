# perf-benchmark Agent 指南

## 项目使命

构建并维护一个小型、流式的 LLM 性能测试内核，保证请求计时准确、内存有界、各阶段可替换，并且只产生一个持久化的 SQLite 结果文件。

优先设计接口窄、能力深的模块。主执行路径必须明确且易于追踪。

## 不可违背的决策

- 不保留向后兼容。删除废弃的 API、路径、配置、别名、fallback 和 migration 代码。
- 采用满足当前需求的最简单完整实现，不增加预防性抽象。
- 生产环境 Python 代码保持在 10,000 行以内。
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
  executor.bind + metrics.bind + saver.open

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

### StreamingInput

- 统一管理 `DatasetSource`、loader/normalization/selector Arrow stream 和 `SessionDecoder`。
- 区分自然耗尽、取消和失败。
- 强制校验 canonical Arrow schema 以及 Session/Turn 顺序约束。
- Scheduler 在输入未耗尽且未发生取消时提前返回，属于实现错误。

### ExecutionEngine / SessionRunner

- 统一管理 runtime prepare、Turn 执行、取消、metrics 记录、增量持久化和 runtime close。
- 同一个 Session 中的 Turn 必须串行执行。
- Session 失败后取消剩余 Turn。
- 在并发执行时安全聚合 Session 和 Trial 的终态。

### Scheduler Plugin

- 管理 admission、排序、并发、worker 和有界预取。
- 只与 `TrialController` 交互；每个打开的 Trial 提供可重放的 `SessionStream` 和 `SessionRunner`。
- 可以创建一个 Trial，或创建严格串行执行的多个 sweep Trial。
- 不得访问 runtime、metrics collector 或 result sink 的内部实现。

## Stage Plugin 规则

- 一个 Stage Plugin 完整替换一个 Stage 的能力。
- Plugin 接口定义在 `perf_benchmark/pipeline/contracts.py`。
- Plugin 实现在 `perf_benchmark/plugins/<stage>/<plugin>/` 下。
- Plugin 表示 Stage 的具体能力实现，不区分内置、外部或第三方来源。
- 新增 Plugin 后必须在 `perf_benchmark/plugins/__init__.py` 中显式注册，不使用自动扫描、entrypoint、module 或 manifest 发现机制。
- Stage 元数据属于 `PluginSpec`，不要在 Plugin 实例中重复定义名称、版本等属性。
- 协议相关的请求构造和响应解析必须保留在 Executor Plugin 内。
- retry、并发、速率和 admission 策略必须放在 Scheduler Plugin 或其私有策略内。
- 不要将内部辅助函数暴露为公共生命周期事件。

## Hook 规则

Hook 是可选扩展，不是 Stage 实现。只有显式的 inline Interceptor Event 可以修改数据流。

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

- Stage 边界使用 `pyarrow.RecordBatch`，禁止将整个数据集物化为 Python 对象。
- Loader 通过 `DatasetSource` 输出有界 raw Arrow batch；常见格式复用 HF Datasets，顶层 JSON array 使用 DuckDB，XLSX 使用 OpenPyXL read-only。
- Loader 的同步 Reader 必须通过单线程、有界队列桥接到 asyncio，并同时受行数提示和 16/64 MiB 字节预算约束。
- Normalization 每次最多完整物化一条源记录，并将 canonical 正文写入一次性 Run PayloadStore。
- Selector、DuckDB、ReplayStore 和 Scheduler 只处理类型化 `PayloadRef` 与 metadata，不得复制正文。
- Executor 必须消费统一的 canonical `PayloadRef`，并从 PayloadStore 分块组合协议请求体。
- Loader 按配置的有限 RecordBatch 流式读取；Normalization 必须逐条转换正文，不得对正文 Batch 调用 `to_pylist()`。
- 请求正文写入 Run 临时 PayloadStore，领域对象和 canonical Arrow 只持有引用；发送时由异步生成器按需读取，不得预构造完整 request body。
- PayloadStore 写入使用共享的全局有界生产消费队列；请求发送读取直接服从 HTTP socket 反压，不得为每个请求增加预取队列。
- canonical Arrow schema 由流式 Pipeline 契约统一管理。
- 内存必须受 batch 大小、单个 Session、Scheduler 并发/预取以及 writer 队列容量约束。
- 尚未从 `SessionStream` 解码的行不是领域对象。
- 取消时持久化已 admitted 和 active 的部分结果，不为尚未读取的输入虚构实体。
- 禁止在 asyncio event-loop 线程中同步执行 DuckDB 或 SQLite 操作。
- 数据库 writer 必须有界、由单线程独占，并在 `finalize()` 中完整 flush。
- HTTP 接收时间戳必须在字节到达时记录，早于 JSON/SSE 解析和 Hook 分发。
- 正文只允许在临时 PayloadStore 中流式读写；领域对象、Hook、日志和 SQLite 禁止保存正文。
- TTFT、ITL、TPOT 和 E2E 不得包含协议解析、Hook 或数据库延迟。
- 全局日志必须通过后台线程异步输出，不得在 event loop 中格式化、写流或 flush。
- SSE chunk、occupancy 等高频性能事件不得逐条写全局日志；没有订阅 Hook 时必须走无 Event 分配的快速路径。
- Run 结束后必须等待已入队日志完整输出，但日志 flush 不得进入请求测量区间。

## 指标与结果

- Runtime 和 transport 记录事实；Metrics 负责公式和聚合语义。
- Turn 持久化前必须完成该 Turn 的 measurements 计算。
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
  hooks/        Hook 契约、注册、分发和发现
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
