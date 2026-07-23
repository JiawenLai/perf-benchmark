# 数据格式

支持 JSONL、JSON array/object、目录、Arrow、HuggingFace、CSV、XLSX、Parquet 和 synthetic-token。

大数据集会流式读取并写入 SQLite prepared snapshot，不会把整个数据集一次性载入内存。

`synthetic-token` 不在 trial 运行中临时造数据。reader 会在 dataset `prepare()` 阶段按 seed 流式生成，经过 normalizer/builder 后冻结到 prepared SQLite；trial 只读取冻结结果。详细配置、TXT 语料和 profile 驱动生成见 [合成数据生成](synthetic-generation.md)。

如需新增物理格式、adapter 或 recipe，请参考[开发者扩展指南](extending.md)。
