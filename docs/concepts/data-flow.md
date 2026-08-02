# 数据处理流程

数据准备固定经过 reader、adapter、transform、builder、prepared snapshot 和 selection 六个阶段：

1. reader 流式读取 JSON/JSONL、CSV、XLSX、Parquet、Arrow、目录或 HuggingFace 数据集；
2. adapter 将记录语义转换为统一 `NormalizedRequest(ModelInput)`；
3. 可选 transform 对已归一化记录逐条执行过滤、脱敏或字段覆盖；
4. workload 自动选择 builder，构建独立请求或会话/turn；
5. prepared snapshot 原子写入 SQLite 工作库；
6. selector 和 orderer 产生冻结的 Selection；
7. allocator 为每个 Trial 固定 warmup/measured rank window；
8. async `WorkloadFeed` 按 rank window 只读供给 runtime。

这些阶段对应固定主流程中的强类型 Hook Slot。Plugin 只是某个 Slot 的具体实现和
配置快照；它不能接管主流程，也不能在运行中注册或重排。典型执行顺序是：

```text
DatasetReader -> RecordAdapter -> DatasetTransform* -> WorkloadBuilder
              -> prepared snapshot -> Selector -> Orderer -> Selection
              -> Allocation -> WorkloadFeed -> LoadEngine
```

`format` 只决定物理 reader，`adapter` 只解释记录语义，`transform` 只处理
`NormalizedRequest`。它们不与 HTTP protocol 互相调用；protocol 在请求阶段消费
`ModelInput` capability。

`WorkloadFeed` 是 Selection 与 runtime 之间的唯一数据 seam。它只接收冻结的 `FeedPlan`，
不重新解释 raw workload config；SQLite adapter 使用 `mode=ro`，并把连接、查询和 turn 读取放到
单 worker thread。`prefetch_units` 与 `prefetch_mb` 同时限制每次供给，单条 unit 超过 byte 上限时
显式失败。feed diagnostics 记录 unit/byte high-water 和等待时间，close 可重复执行。

Prepared snapshot 包含完整规范化数据，Selection 只保存本次候选及顺序，Allocation 再描述每个
Trial 使用哪些 rank。三者的 identity 分开持久化，因此可以回答“原始数据如何准备、选中了什么、
某个 Trial 实际消费了哪一段”。

完整数据流及其与运行时、结果事实的连接见：[架构与运行流程](../../bluemap/architecture-diagrams.md)。
