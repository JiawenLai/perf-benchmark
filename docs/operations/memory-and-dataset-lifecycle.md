# 内存与数据生命周期

内存主要受 `ingest_batch_bytes`、`prefetch_mb`、`prefetch_units`、活跃会话数和在途请求数影响，不随数据集总行数线性增长。调度器内存配置中 `1 MB = 1024 × 1024 bytes`。

`cache_policy = "run-scoped"` 可在运行结束后删除 prepared snapshot；`max_work_db_bytes` 可限制工作库占用。
