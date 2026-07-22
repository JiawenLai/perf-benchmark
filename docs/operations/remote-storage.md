# 远端存储运维

当前远端 sink 使用 MySQL，但公共配置保持 `remote` 命名。

手动补偿同步：

```bash
uv run perf-benchmark sync-remote --db-file results/run.db
uv run perf-benchmark sync-remote --db-dir results/
```

不要在配置中使用 `push_mysql` 或 `[output.mysql]`。
