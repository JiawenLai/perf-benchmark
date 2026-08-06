# 远端同步

当前实现提供：

```bash
uv run perf-benchmark sync --db-file results/run.db
uv run perf-benchmark sync --db-dir results/
```

该命令从 SQLite outbox 补偿同步到已记录的远程实现。Run 配置使用
`[[results.sinks]] kind="mysql"`；补偿命令不重新读取 Run TOML。

MySQL 连接只从 `PERF_MYSQL_HOST`、`PERF_MYSQL_PORT`、`PERF_MYSQL_USER`、
`PERF_MYSQL_PASSWORD` 和 `PERF_MYSQL_DB` 读取。成功时 stdout 仅输出包含
`attempted`、`delivered` 和 `failed` 的 JSON document。
