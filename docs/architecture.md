# 八阶段 LLM 基准内核

## 固定数据流

| Stage | 输入 | 输出与责任 |
| --- | --- | --- |
| loader | 数据集配置 | 有界 raw Arrow batch |
| normalization | raw Arrow batch | canonical Arrow batch 与 PayloadRef |
| selector | canonical Arrow stream | 筛选后的完整 Session rows |
| executor | Run + StageContext | lazy `ExecutorFactory` |
| scheduler | Run + RunContext.factory | 状态、响应和原始 measurements |
| metrics | 完成调度的 Run | 各层派生 metrics |
| saver | Run | SQLite database artifact |
| exporter | Run | 控制台摘要 |

所有 Stage 必须显式配置。Normalization 和 Selector 逐批流式转换；直到 ReplayStore 解码时，
canonical row 才成为 `Session` 和 `Turn` 领域对象。

## Plugin、Strategy 与 Hook

Stage Plugin 完整替换阶段实现，按 Stage 分包并由 `StageRegistry` 显式注册，不做自动扫描。

runtime、SSE、固定并发、未来 retry/backoff 都是 Executor 或 Scheduler 的内部策略，不通过
Hook 决定控制流。

Lifecycle Hook 由独立 `HookRegistry` 和 `EventDispatcher` 管理。Fact Event 默认 background，
接收最小不可变 snapshot；Interceptor Event 只能 inline，并按配置顺序传递返回 payload。
未配置 Event 时 Dispatcher 不创建任务。外部 Hook 通过 `perf_benchmark.hooks` entrypoint 或
`hooks.modules/manifests` 注册。

全局 logging 固定记录 Event 和 Hook 的 started/completed/failed，不参与 Hook Registry。

## Runtime 与性能时间

closed-loop scheduler 仅在存在 pending Turn 时创建 runtime。一个 Run 只创建一个 runtime 和
一个 `aiohttp.ClientSession`。Session 内 Turn 串行，不同 Session 由固定 worker 并发。

openai-chat runtime 固定调用 `/v1/chat/completions`，使用 streaming 和 usage。Snapshot Turn
直接流式转发完整 canonical 请求输入；recorded Turn 用数据集回答组装历史；live Turn 用上一轮
实测回答组装历史。所有正文都只存在 PayloadStore，Session/Turn、Hook、日志和 SQLite 只保留
引用或统计值。
`stream.chunk.received` 先记录 `perf_counter_ns` 和 Turn measurements，再投递 background Hook，
避免 Handler 耗时进入 TTFT、ITL 和 TPOT。

性能保护线是测试验收标准，不是生产运行时策略。生产路径只记录原始观测并通过
有界队列与 socket 反压维持资源边界；不得根据 event-loop lag、吞吐比、in-flight
占用率、server write 等待或队列满载阈值做隐式拒绝、降级、限流或自动改写。
这些阈值只存放在显式启用的性能压力测试中。

## Measurements、Metrics 与 SQLite

`measurements` 保存 runtime 与 scheduler 原始观测，`metrics` 保存派生指标。标准 metrics 覆盖
完整目录；不可观测项目使用 unavailable reason。

SQLite schema 只有 `schema_info`、`runs`、`trials`、`sessions`、`turns`、`metric_points`。
同库追加不同 Run；结构不兼容时直接失败，不迁移。单事务保存四层事实和指标，不保存请求、
响应、凭据或生命周期正文。
