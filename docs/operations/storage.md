# 本地与远端结果保存

默认行为是保存本地 SQLite；配置 `[output.remote]` 后默认同时推送远端。

```toml
[output]
result_db = "results/run.db"
save_local = true
push_remote = true

[output.remote]
host = "db.example"
port = 3306
user = "benchmark"
password = "..."
database = "perf"
```

只保存本地：

```toml
[output]
result_db = "results/run.db"
save_local = true
push_remote = false
```

只推送远端：

```toml
[output]
result_db = "results/run.db"
save_local = false
push_remote = true

[output.remote]
host = "db.example"
port = 3306
user = "benchmark"
password = "..."
database = "perf"
```

远端连通性会在正式压测前检查。每次同步使用一个 execution ID；MySQL 在同一事务中写入
Run、Trial 投影和 completed Post-process Execution。只有事务完成且本地 outbox 标记 delivered
后，remote-only 模式才删除本次 Run 创建的临时 SQLite；任一步失败都会保留数据库并记录
failed execution，后续重试追加新的 execution，不覆盖历史。
