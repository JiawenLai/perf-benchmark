# 数据处理流程

> Agent 内部设计材料；公开架构以 `docs/architecture.md` 为准。

数据准备由 `WorkloadPreparer.prepare(...)` 驱动一条固定主链：

```text
Dataset Resource Locator
  -> fixed Dataset Loader
  -> bounded Arrow ProfileInputBatch
  -> Dataset Compatibility Profile
  -> Canonical Workload Records + Workload Candidates
  -> Prepared Dataset
  -> fixed Selection Policy + Trial Allocation
  -> selected-only Prepared Workload + Media References
  -> bounded Workload Feed
  -> LoadEngine
```

Profile 是唯一可从仓库外扩展的数据准备 Slot。Loader、Generation、Workload Construction、
Selection、Allocation、媒体本地化、序列化与 Feed 都由 chassis 固定拥有。Profile 只接收
宿主提供的有界批次，输出 canonical records 和 payload-free rejection facts，不能读取结果库、
运行队列、HTTP target 或全局配置。

Prepared Dataset 保留完整 candidate universe 和媒体 locator；Selection 先冻结候选 ID 与顺序，
Trial Allocation 再冻结 warmup/measured rank，最后只物化被选中的请求/Session 与媒体。
Load Execution 只读取 Prepared Workload，不重开源数据、不运行 Profile、不执行 Selection。

运行侧 `application.workload_feed.WorkloadFeed` 同时受 unit 和 byte 上限约束，阻塞的 Arrow、
DuckDB、feed 与结果写入工作均离开 event loop。事实摄取使用有界队列；HTTP connector 数量由
冻结的并发上限约束。
