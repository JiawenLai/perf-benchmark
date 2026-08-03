# 本地与远程结果保存

每次 Run 必须写入并保留 canonical SQLite 事实库。它包含 Run/Trial、Logical Request、
Attempt、Session、metric point、manifest、diagnostic 和后处理事实，报告和远程投影都从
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
host = "db.example"
port = 3306
user = "benchmark"
password = "..."
database = "perf"
connect_timeout_s = 5
```

Result Sink 只在 benchmark 热路径结束、本地事实提交后运行。每次同步使用新的
Post-process Execution ID；成功或失败都追加可追溯事实，重试不覆盖历史。远程
成功后也不删除本地 SQLite。

## 手动补偿同步

当前远程 Result Sink 使用 MySQL。Run 已在 SQLite outbox 中保存冻结的远端投影和目标配置，
补偿命令不重新读取原 Run TOML：

```bash
uv run perf-benchmark sync-remote --db-file results/run.db
uv run perf-benchmark sync-remote --db-dir results/
```

每次补偿执行都会追加独立 Post-process Execution。失败保留错误和 retry 状态；成功只更新该次
execution/outbox，不改写 Run、Trial、Logical Request 或 Attempt 事实。

SQLite schema 和投影事务见[结果生命周期](../concepts/result-lifecycle.md)与
[SQLite 结果库](../reports/sqlite-schema.md)。

## 公式重投影

升级指标公式后，可从 canonical v5 事实重新生成当前版本 metric points：

```bash
uv run perf-benchmark reproject --db results/run.db --run-id RUN_ID --dry-run
uv run perf-benchmark reproject --db results/run.db --run-id RUN_ID
```

旧公式点继续保留；命令不修改 Logical Request、Attempt、Session、Arrival 或 Run manifest。
未知/历史 schema、未完成 Trial、缺少有效 measured boundaries 或 projection contract 不匹配都会在写入前失败。
