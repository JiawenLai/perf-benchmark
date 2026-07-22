# 远端同步

当前实现提供：

```bash
uv run perf-benchmark sync-remote --db-file results/run.db
uv run perf-benchmark sync-remote --db-dir results/
```

该命令从 SQLite outbox 补偿同步到当前远端实现。公共配置仍使用 `[output.remote]` 和 `push_remote`，不把 MySQL 名称暴露为配置字段。
