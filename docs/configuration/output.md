# Output 配置

`[output]` 控制运行时结果队列、SQLite 落盘、控制台展示和可选的远端 MySQL 同步。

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
password = "secret"
database = "perf"
connect_timeout_s = 5
```

## `[output]` 字段

| 字段 | 类型 | 必填/默认值 | 作用和效果 |
|---|---|---|---|
| `result_db` | 路径 | 必填 | 本次运行使用的 SQLite 数据库路径。即使配置仅远端保存，运行期间也会先使用该本地数据库。 |
| `console` | 布尔 | `true` | 是否在终端输出运行进度和摘要；不影响数据库指标采集。 |
| `save_local` | 布尔 | `true` | Run 完成后是否保留 `result_db`。为 `false` 时，只有远端同步成功后才删除本地库。 |
| `push_remote` | 布尔/null | `null` | 远端推送开关。`null` 表示只要配置了 `[output.remote]` 就启用；`false` 强制关闭；`true` 要求必须配置 remote。 |
| `result_queue_size` | 正整数 | `1000` | 内存中的结果事件队列上限。过小可能增加生产者等待，过大会增加峰值内存。 |
| `result_batch_size` | 正整数 | `200` | SQLite 每批写入的最大事件数。增大可减少事务次数，但单批停顿和内存会增加。 |
| `result_flush_interval_s` | 正数 | `0.2` | 即使未达到 batch size，也按该秒数刷新一批。减小可降低结果滞留时间，但会增加写事务。 |
| `remote` | 子表/null | 未配置 | MySQL 连接配置。存在时默认启用本地+远端模式，除非 `push_remote = false`。 |

`result_queue_size`、`result_batch_size` 和 `result_flush_interval_s` 调整的是客户端结果写入开销，不改变服务端负载目标；设置极端值可能反过来让客户端成为瓶颈。

## `[output.remote]` 字段

| 字段 | 类型 | 默认值/环境变量 | 作用 |
|---|---|---|---|
| `host` | 非空字符串 | `PERF_MYSQL_HOST` 或 `10.57.2.144` | MySQL 主机 |
| `port` | 正整数 | `PERF_MYSQL_PORT` 或 `33066` | MySQL 端口 |
| `user` | 非空字符串 | `PERF_MYSQL_USER` 或 `root` | 登录用户 |
| `password` | 字符串 | `PERF_MYSQL_PASSWORD` 或空字符串 | 登录密码；配置快照中脱敏 |
| `database` | 非空字符串 | `PERF_MYSQL_DB` 或 `aicp_perf_test` | 目标数据库 |
| `connect_timeout_s` | 正数 | `5.0` | 启动前连通性检查和连接超时秒数 |

不建议依赖代码内的远端地址默认值；团队环境应显式配置或统一使用环境变量。

## 保存模式

| 配置 | 实际效果 |
|---|---|
| 只写 `result_db` | 仅本地 SQLite |
| 配置 `[output.remote]`，不写 `push_remote` | 本地 SQLite + 远端 MySQL |
| `push_remote = false` | 即使存在 remote 也只保存在本地 |
| `save_local = false` 且 remote 生效 | 远端同步成功后删除本地 SQLite；失败时保留以便补偿 |
| `save_local = false` 且远端未启用 | 配置校验失败 |

正式压测开始前会检查远端连通性。运行结束后的推送通过 outbox 处理；失败时本地库保留，可使用手动补偿命令。具体流程见 [远端保存](../operations/remote-storage.md)。

## 推荐配置

仅本地：

```toml
[output]
result_db = "results/run.db"
save_local = true
push_remote = false
```

本地和远端都保留：

```toml
[output]
result_db = "results/run.db"

[output.remote]
host = "mysql.example"
user = "benchmark"
password = "secret"
database = "perf"
```
