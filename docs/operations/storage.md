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
