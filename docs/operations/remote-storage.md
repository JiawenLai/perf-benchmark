# 远端存储运维

当前远程 Result Sink Plugin 使用 MySQL，在 `[[results.sinks]]` 中配置
`kind="mysql"`。Canonical SQLite 始终保留。

手动补偿同步：

```bash
uv run perf-benchmark sync-remote --db-file results/run.db
uv run perf-benchmark sync-remote --db-dir results/
```

手动命令从 SQLite outbox 补偿同步；每次执行都记录独立后处理事实。
