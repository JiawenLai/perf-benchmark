# 数据格式

支持 JSONL、JSON array/object、目录、Arrow、HuggingFace、CSV、XLSX、Parquet 和 synthetic-token。

大数据集会流式读取并写入 SQLite prepared snapshot，不会把整个数据集一次性载入内存。
