# 本地与远程结果保存

每次 Run 必须写入并保留 canonical SQLite 事实库。它包含 Run/Trial、Logical Request、
Attempt、Session、metric point、dedicated Run/Trial/Scheduling Facts、diagnostic 和后处理事实，报告和远程投影都从
该事实库重新计算。

只保存本地：

```toml
[results]
database = "results/run.db"
```

同时投递 MySQL：

```toml
[results]
database = "results/run.db"

[[results.sinks]]
kind = "mysql"
connect_timeout_s = 5
```

Result Sink 只在 benchmark 热路径结束、本地事实提交后运行。每次同步使用新的
Post-process Execution ID；成功或失败都追加可追溯事实，重试不覆盖历史。远程
成功后也不删除本地 SQLite。

## 手动补偿同步

当前远程 Result Sink 使用 MySQL。Run 已在 SQLite outbox 中保存冻结的远端投影和目标配置，
补偿命令不重新读取原 Run TOML。执行 `run` 或 `sync` 前设置
`PERF_MYSQL_HOST`、`PERF_MYSQL_PORT`、`PERF_MYSQL_USER`、`PERF_MYSQL_PASSWORD` 和
`PERF_MYSQL_DB`：

```bash
uv run perf-benchmark sync --db-file results/run.db
uv run perf-benchmark sync --db-dir results/
```

每次补偿执行都会追加独立 Post-process Execution。失败保留错误和 retry 状态；成功只更新该次
execution/outbox，不改写 Run、Trial、Logical Request 或 Attempt 事实。

SQLite schema 和投影事务见[结果生命周期](../concepts/result-lifecycle.md)与
[SQLite 结果库](../reports/sqlite-schema.md)。
