# Results 配置

Canonical SQLite 事实库是固定底盘，不是可替换 Plugin，不能关闭且始终保留。
Reporter、Exporter 和 Result Sink 只在 benchmark 热路径结束、事实提交后按顺序运行。

```toml
[results]
database = "results/run.db"
queue_size = 1000
batch_size = 200
flush_interval_s = 0.2

[[results.reporters]]
kind = "console"

[[results.exporters]]
kind = "html"
output = "results/run.html"

[[results.exporters]]
kind = "csv"
output = "results/run.csv"

[[results.sinks]]
kind = "mysql"
host = "mysql.example"
port = 3306
user = "benchmark"
password = "secret"
database = "perf"
connect_timeout_s = 5
```

| 字段 | 默认 | 语义 |
|---|---|---|
| `database` | 必填 | canonical SQLite 路径 |
| `queue_size` | `1000` | 事实写入队列上限 |
| `batch_size` | `200` | SQLite 单批最大事件数 |
| `flush_interval_s` | `0.2` | 未满批时的刷新间隔 |
| `reporters` | console | Run 后展示 Plugin 列表 |
| `exporters` | 空 | Run 后导出 Plugin 列表：html/csv/xlsx |
| `sinks` | 空 | Run 后远程投递 Plugin 列表：当前为 mysql |

不需要控制台输出时设置 `reporters = []`。MySQL 是附加 sink，不会把 SQLite 变成临时库或
在同步后删除它。密码、header 和诊断内容均按原值写入配置快照与执行记录。

`run --config case.toml` 会顺序执行 TOML 中的 exporters。已存在的事实库使用独立 CLI：

```bash
uv run perf-benchmark export --db results/run.db \
  --run-id RUN_ID --format html --output results/run.html
```

`export` 故意不支持 `--config`；它只接受 `--db`、Run/Trial 范围、format 和 output
等显式 CLI 参数。每次 Exporter/Sink 执行都保存 Plugin、版本、有效配置、产物路径、
哈希、状态和原始诊断。
