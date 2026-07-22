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

远端连通性会在正式压测前检查。推送成功后，remote-only 模式会删除临时 SQLite；失败时保留数据库。
