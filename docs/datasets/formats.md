# 数据格式

支持 JSONL、JSON array/object、目录、Arrow、HuggingFace、CSV、XLSX、Parquet 和 synthetic-token。

大数据集会流式读取并写入 SQLite prepared snapshot，不会把整个数据集一次性载入内存。

生成 Route 不在 Trial 运行中临时造数据。准备阶段按 Global Seed 流式生成 canonical records，冻结到 Prepared Dataset；Trial 只读取冻结结果。配置见 [Dataset](../configuration/dataset.md)。

如需新增物理格式或 Dataset Profile，请参考[开发者扩展指南](extending.md)。
