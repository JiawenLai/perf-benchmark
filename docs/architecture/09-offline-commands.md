# 辅助命令

CLI 的离线工作流只有以下三个：

```text
stats   -> dataset/workload projection -> prepare -> bounded statistics -> JSON/HTML
export  -> persisted SQLite facts -> renderer -> artifact hash -> JSON summary
sync    -> persisted outbox -> MySQL runtime credentials -> delivery -> JSON counts
```

`stats --config` 只投影 dataset/trials 语义，不要求 target、results 或 quality。直接 stats 要求
`--dataset-profile`，并由固定 Preparation Route 与 Trial kind 推导 unit kind。

`stats`、`export` 和 `sync` 成功时 stdout 都只包含一个 JSON document。它们不访问目标服务；
进度、日志和错误不写 stdout。

## 源码锚点

- `perf_benchmark/cli/runtime.py`
- `perf_benchmark/cli/commands/dataset_stats.py`
- `perf_benchmark/cli/commands/export.py`
- `perf_benchmark/cli/commands/sync.py`
