# 远端同步

当前实现提供：

```bash
uv run perf-benchmark sync-remote --db-file results/run.db
uv run perf-benchmark sync-remote --db-dir results/
```

该命令从 SQLite outbox 补偿同步到已记录的远程实现。Run 配置使用
`[[results.sinks]] kind="mysql"`；补偿命令不重新读取 Run TOML。
