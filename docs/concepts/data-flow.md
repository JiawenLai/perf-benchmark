# 数据处理流程

数据准备固定经过 reader、normalizer、builder、prepared snapshot 和 selection 五个阶段：

1. reader 流式读取 JSON/JSONL、CSV、XLSX、Parquet、Arrow、目录或 HuggingFace 数据集；
2. normalizer 将输入转换为统一请求模型；
3. builder 构建独立请求或会话/turn；
4. prepared snapshot 写入 SQLite 工作库；
5. selector 和 orderer 产生本次 Trial 的 selection。

运行期 cursor 只按 rank 窗口读取，`prefetch_units` 与 `prefetch_bytes` 共同限制内存。
