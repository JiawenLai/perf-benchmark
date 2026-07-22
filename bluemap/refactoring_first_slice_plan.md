# 首个架构重构切片执行计划

> 注：本文档保留为早期分解记录。实际实施以 `bluemap/implementation_blueprint.md` 为准；后者已收缩目录/端口数量，并加入代码量压缩和删除门禁。

## 1. 目标和边界

本计划是 `architecture_refactoring_proposal.md` 中 Phase 0-3 的可执行版。第一个切片只迁移一条链路：

```text
openai-messages single-turn
  -> OpenAI chat streaming
  -> fixed in-flight concurrency
  -> request metrics
  -> SQLite request detail + trial summary
  -> console summary
```

切片完成后，现有 `dynamic` CLI/TOML 和结果核心字段仍可用。本切片不实现多轮状态机、新报告样式或其他协议，但它必须把这些能力所需的边界建立好。

## 2. 实施原则

1. 新核心代码不反向引用 `DynamicRunner`、`ModelBenchmark`、`RequestFuncOutput` 或 `SaveResult`。
2. 兼容代码可以把旧对象转为新模型，但转换只能出现在 legacy adapter/facade。
3. 每次 PR 都必须可独立合并，旧主路径不得处于半迁移状态。
4. 先用 fixture 证明行为，再切换主路径。
5. 性能对比不只看测试通过，还要看压测客户端 CPU、event-loop lag 和发送时间偏差。

## 3. PR 0：行为基线和契约

### 新增文件

```text
tests/contract/
  test_legacy_openai_chat.py
  test_legacy_metrics_golden.py
  test_legacy_sqlite_schema.py
tests/fixtures/openai_chat/
  stream_success.jsonl
  stream_reasoning.jsonl
  stream_tool_call.jsonl
  stream_usage_only.jsonl
  non_stream_success.json
  http_4xx.json
tests/fixtures/events/
  request_success.jsonl
  request_failure.jsonl
tests/golden/
  request_metrics.json
  trial_summary.json
```

### 工作项

- 保存一组真实但已脱敏的 OpenAI compatible stream chunk。
- 固定 TTFT、E2E、TPOT、ITL、prompt/completion/cached token 的单位和公式。
- 固定 `summary_data` 对当前 exporter 必需的字段子集，不要将整张宽表都当成永久 API。
- 建立 stream success、HTTP error、protocol error、timeout 和 cancellation 的 outcome 对照表。
- 写一个基准命令记录旧链路对固定 fake server 的客户端资源开销和结果。

### 完成标准

- fixture 不需要真实推理服务。
- 后续新 decoder/reducer 可以直接重用这批 fixture。
- 已知错误在测试名或 xfail reason 中明示，不伪装成正确契约。

## 4. PR 1：领域模型和事件契约

### 新增文件

```text
benchmark/domain/
  __init__.py
  ids.py
  inputs.py
  workload.py
  results.py
  events.py
  errors.py
benchmark/ports/
  __init__.py
  clock.py
  event_sink.py
benchmark/adapters/legacy/
  __init__.py
  sample_request.py
tests/domain/
  test_models.py
  test_events.py
  test_legacy_sample_request_adapter.py
```

### 最小模型

- ID：`RunId`、`TrialId`、`RequestId`、`SessionId`、`TurnId`。
- 输入：`ChatInput`、`EmbeddingInput`、`RerankInput`、`AudioInput`。
- workload：`RequestTemplate`、`RequestSpec`、`ConversationTrace`、`Turn`。
- result：`RequestResult`、`RequestOutcome`、`ErrorCategory`。
- event：`RequestScheduled`、`RequestStarted`、`FirstOutputReceived`、`RequestCompleted`、`RequestFailed`、`RequestCancelled`。

### 工作项

- 所有模型使用 frozen dataclass 或等价不可变结构。
- 事件使用可版本化 envelope，payload 不使用裸 `dict`。
- `SystemClock` 同时提供 wall time 和 monotonic ns，测试用 `FakeClock`。
- `SampleRequestAdapter` 负责将旧 `SampleRequest` 转为新 input；新 domain 不 import 旧类。
- 在 CI 中加入依赖检查，禁止 domain import aiohttp/pydantic/pandas/sqlite/tqdm。

### 完成标准

- domain 单测无网络、文件系统和数据库 I/O。
- chat/embedding/rerank/audio 不再通过同一个 `prompt: object` 区分。
- 同一 request 的 ID 可稳定贯穿全部事件。

## 5. PR 2：OpenAI chat 协议与 HTTP 传输拆分

### 新增文件

```text
benchmark/ports/transport.py
benchmark/ports/inference_client.py
benchmark/adapters/protocols/openai_chat/
  __init__.py
  encoder.py
  decoder.py
  client.py
benchmark/adapters/transport/
  __init__.py
  aiohttp.py
tests/protocols/openai_chat/
  test_encoder.py
  test_stream_decoder.py
  test_non_stream_decoder.py
tests/transport/
  test_aiohttp_transport.py
```

### 工作项

- encoder 只做 `RequestSpec + Target -> HttpRequest`，并检查 input capability。
- decoder 只做 bytes/JSON -> protocol-neutral response event，不访问 aiohttp。
- transport 只管 connection pool、timeout、header、HTTP status 和 byte stream。
- client 组合 encoder/transport/decoder，不统计 percentile，不写 SQLite。
- API key 由 target credential provider 注入，不从全局 `OPENAI_API_KEY` 强制读取。
- extra headers 必须有明确的合并和覆盖规则，并测试 Authorization 不会在日志中泄露。
- 在旧 `async_request_openai_chat` 后面加兼容适配器，先不删 registry 入口。

### 完成标准

- 所有 decoder 测试离线运行。
- fake HTTP server 能验证 stream、non-stream、HTTP 4xx/5xx、timeout 和 cancel。
- 旧 `openai-chat` registry 调用的核心输出与 golden contract 一致。
- 新 client 不 import metrics/repository/reporter。

## 6. PR 3：请求执行、事件流和 FixedInFlight

### 新增文件

```text
benchmark/application/run_trial.py
benchmark/execution/
  __init__.py
  request_executor.py
  runtime.py
benchmark/scheduling/
  __init__.py
  state.py
  fixed_in_flight.py
benchmark/events/
  __init__.py
  publisher.py
tests/execution/
  test_request_executor.py
tests/scheduling/
  test_fixed_in_flight.py
  test_runtime_cancellation.py
```

### 工作项

- `FixedInFlight` 只管 in-flight slot 和数据源耗尽，不计算指标。
- `RequestExecutor` 保证每个 request 只有一个 terminal event。
- runtime 负责 task lifecycle、graceful drain 和 cancellation，不自己打印或建表。
- publisher 对必需事件提供有界 backpressure，progress subscriber 可合并快照。
- 预热、steady 和 drain 作为显式 phase 进入事件和 trial context。

### 确定性测试

1. fake clock 下的请求开始顺序确定。
2. 任何时刻 `in_flight <= configured_limit`。
3. 数据源耗尽后不再创建 task，已发请求可正常 drain。
4. timeout/cancel 释放 slot 且仅产生一个 terminal event。
5. subscriber 变慢时，不丢失 request terminal event，且队列高水位可观测。

### 完成标准

- 新 runtime 可使用 fake inference client 完成整个 trial。
- runtime/scheduler 不 import aiohttp/sqlite3/pandas/tqdm。
- 与旧 dynamic fixed-concurrency 在同一 fake server/fixture 上的发送数和核心 request 结果一致。

## 7. PR 4：指标 reducer、SQLite repository 和 console

### 新增文件

```text
benchmark/metrics/
  reducers.py
  formulas.py
  models.py
benchmark/ports/repository.py
benchmark/adapters/persistence/
  sqlite.py
  migrations/001_initial.sql
benchmark/adapters/reports/
  console.py
benchmark/adapters/legacy/
  dynamic_result.py
tests/metrics/test_golden_events.py
tests/persistence/test_sqlite_contract.py
tests/reports/test_console.py
```

### 工作项

- reducer 从事件生成 `RequestMetrics` 和 `TrialSummary`，指标公式只定义在 `formulas.py`。
- repository 写 runs/trials/request_results/metric_points，使用单 writer 和批量事务。
- migration 带 schema version，不在 executor 中临时 `CREATE TABLE`。
- legacy result adapter 将 `TrialSummary` 映射为现有 `summary_data`/exporter 需要的字段，过渡期双写并对比。
- console renderer 只消费 report/summary model，不引用 accumulator 内部状态。

### 完成标准

- `events fixture -> reducer -> summary` 与 golden 一致。
- 在线结果与从持久化事件离线重算结果一致。
- 现有 exporter 的必需列在兼容期间仍可查询。
- 关闭 Excel/MySQL/console 不会改变请求执行。

## 8. PR 5：旧 dynamic 入口切换

### 修改文件

```text
benchmark/runner/dynamic.py
benchmark/runner/base.py
benchmark/config/config_parser.py
benchmark/config/args_parser.py
main.py
```

### 工作项

- 将旧 ConfigModel 翻译为新 trial config，不立即改用户 TOML。
- `DynamicRunner` 仅组装 compatibility facade 并调用 `RunTrial`。
- 将构造函数中的预热副作用移到 use case phase。
- 增加临时 feature flag，允许 CI 对同一 fixture 跑 old/new 引擎，不将此 flag 变成长期公开参数。
- 在指标、请求数、错误分类、SQLite 记录数和客户端开销都符合阈值后，默认切新引擎。

### 完成标准

- 现有 dynamic 核心测试通过。
- 旧 TOML 和常用 CLI 例子不需修改。
- 一次 run 能按 run/trial/request 追溯。
- 新引擎的 p95 发送调度偏差和客户端 CPU 不显著劣于行为基线；具体阈值在 PR 0 根据测试环境固定。

## 9. 首个切片之后

只有 PR 0-5 全部完成后，再按以下顺序扩展：

1. `RequestRate` 和 `TimestampReplay`，共用新 runtime/events/metrics/repository。
2. `ConversationTrace` 数据适配与会话状态机。
3. `FixedActiveSessions`，增加 session reducer。
4. `SessionRequestRate`，增加 admission policy、READY queue 和 unmet token 指标。
5. 旧 multi-turn compatibility facade。
6. HTML/Excel/compare 转为从 repository 查询的 report use case。

这个顺序保证多轮功能是对已验证核心的策略扩展，而不是第三套独立执行器。
