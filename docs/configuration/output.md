# Output 配置

```toml
[output]
result_db = "results/run.db"
console = true
save_local = true
push_remote = true
result_queue_size = 1000
result_batch_size = 200
result_flush_interval_s = 0.2

[output.remote]
host = "remote.example"
port = 3306
user = "benchmark"
password = "..."
database = "perf"
connect_timeout_s = 5
```

语义：

- 默认 `save_local = true`；
- 配置 `[output.remote]` 且未显式关闭 `push_remote` 时，默认本地保存并推送远端；
- `push_remote = false`：仅本地；
- `save_local = false`：仅远端，运行期间使用临时 SQLite；
- 两者都关闭会校验失败；
- 正式压测开始前检查远端连通性，推送失败时保留本地库。

公共配置使用 `remote` 和 `push_remote`，不使用 `mysql` 命名。当前具体远端实现和手动补偿命令见 [远端保存](../operations/remote-storage.md)。
