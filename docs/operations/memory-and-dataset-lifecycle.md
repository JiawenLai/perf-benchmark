# 内存与数据生命周期

准备期加载内存由 `dataset.memory_budget_mb` 统一约束批次、文件窗口、Provider 缓冲和文件并发；运行期还受 `prefetch_mb`、`prefetch_units`、活跃会话数和在途请求数影响，不随数据集总行数线性增长。调度器内存配置中 `1 MB = 1024 × 1024 bytes`。

`cache_policy = "run-scoped"` 会在运行结束后删除 Prepared Dataset。`reuse` 只保留完整的
Prepared Dataset；需要重新准备时，运行 `perf-benchmark clear-prepared-cache --work-dir WORK_DIR`。
