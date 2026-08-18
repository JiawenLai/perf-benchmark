# 结果生命周期

> Agent 内部设计材料；公开结果说明以 `docs/results.md` 为准。

`results.database` 指定的 canonical SQLite 是唯一事实库。写入和派生分成四个 module：

```text
PersistedFactIngestion
  -> logical request / attempt / arrival / session facts
  -> TrialProjection (single transaction)
  -> RunProjection (single transaction)
  -> PostProcessExecutions (append-only export/sync history)
```

## Trial 开始与事实摄取

Trial 开始时写入 workload config、Selection/Allocation Facts、projection policy、projection contract/formula
version。`PersistedFactIngestion` 使用有界 `asyncio.Queue` 分批写入 terminal event facts；queue high-water
受 `results.queue_size` 约束，SQLite batch 工作不在 event loop 中执行。

Logical Request 与 Attempt 分开保存。Retry 复用 `request_id` 并创建新的 `attempt_id`；Rejected、
Expired 和 Unmet Permit 分别进入 logical/arrival facts，不伪装成 HTTP failure。Session lifecycle 也按
独立事实保存。

## Trial 原子投影

事实摄取关闭后，`TrialProjection` 在一个 SQLite transaction 中：

1. 读取 Trial 开始时冻结的 projection policy；
2. 从 persisted facts 重新计算 summary、quality 和 workload windows；
3. 写入带 `formula_version` 的 `metric_points` 和 diagnostics；
4. 删除只在 Trial 期间使用的 `metric_samples`；
5. 写入 `steady_duration_ns`，最后把 Trial 标记为 `completed`。

任一步失败都不能提交部分完成状态。workload-window 使用 ordered cursor 单次消费，Python 辅助内存
不随成功请求数线性增长。

## Run 与后处理

所有 Trial 完成后，Run projection 读取已提交 Trial facts，原子完成 Run 并按配置写入远端 outbox。
Reporter、Exporter 和 Result Sink 只能读取已持久化事实，不能关闭、替换或删除本地 SQLite。

每次 export 或 remote sync 都创建新的 Post-process Execution ID，成功、失败、重试、产物路径和哈希
追加保存，不覆盖原 Run。远端投递成功也不会删除本地事实库。

表和版本细节见 [SQLite 结果库](../reports/sqlite-schema.md)，指标口径见
[指标与报告](../reports/metrics.md)。

事实摄取、投影和后处理关系见：[结果、报告与后处理流程图](../architecture/08-results-and-post-processing.md)。
