# 数据处理流程

数据准备固定经过 reader、adapter、transform、builder、prepared snapshot 和 selection 六个阶段：

1. reader 流式读取 JSON/JSONL、CSV、XLSX、Parquet、Arrow、目录或 HuggingFace 数据集；
2. adapter 将记录语义转换为统一 `NormalizedRequest(ModelInput)`；
3. 可选 transform 对已归一化记录逐条执行过滤、脱敏或字段覆盖；
4. workload 自动选择 builder，构建独立请求或会话/turn；
5. prepared snapshot 写入 SQLite 工作库；
6. selector 和 orderer 产生本次 Trial 的 selection。

这些阶段对应固定主流程中的强类型 Hook Slot。Plugin 只是某个 Slot 的具体实现和
配置快照；它不能接管主流程，也不能在运行中注册或重排。典型执行顺序是：

```text
DatasetReader -> RecordAdapter -> DatasetTransform* -> WorkloadBuilder
              -> prepared snapshot -> Selector -> Orderer -> cursor
```

`format` 只决定物理 reader，`adapter` 只解释记录语义，`transform` 只处理
`NormalizedRequest`。它们不与 HTTP protocol 互相调用；protocol 在请求阶段消费
`ModelInput` capability。

运行期 cursor 只按 rank 窗口读取，`prefetch_units` 与 `prefetch_bytes` 共同限制内存。
