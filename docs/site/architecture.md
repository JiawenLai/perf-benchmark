# 架构与扩展

八个 Stage 如何组成执行链，以及 Plugin 与 Hook 可以修改什么。

## 八个 Stage

```text
组装   Loader → Normalization → Selector → PreparedCorpus
每轮   Scheduler → SessionRunner → Executor → Metrics → Saver
收尾   Metrics finalize → Saver finalize → Exporter
```

领域层级为 Run → Trial → Session → Turn。Trial 之间按计划执行，同一 Session 的 Turn 串行执行。每个 Turn 可有多个 Attempt，最终 Attempt 决定 Turn 主指标。

## 事实与资源所有权

准备阶段把规范化正文存入临时 BlobStore，并保存请求计划。执行时通过只读 mmap 视图按需交付正文。Python 负责调度和协议请求准备，进程内 Rust Host 负责 HTTP 传输、接收时间戳、SSE framing、取消和资源释放。五个 Executor 支持 Chat、Completions、Responses、Embeddings 和 Rerank。

## Plugin 与 Hook

Plugin 替换一个 Stage 的业务策略，公共 Host 负责生命周期与测量约束。`run.before_start` 和 `trial.before_start` 可 inline 拦截，只有后者可写 Trial 请求参数。其余 Hook 后台观察不可变事实。

## 结果交接

Metrics 与 Saver 使用独立有界队列，可靠交接失败会使 Run 失败。运行期提交 SQLite，收尾校验封存 Parquet。Exporter 与工作台经 ResultReader 读取，诊断消费已提交事实。

阅读[架构详解](../architecture.md)和[Plugin 契约](../plugin-runtime.md)。
