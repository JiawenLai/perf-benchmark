# CLI

```text
perf-benchmark {run,stats,export,sync,web,tui}
```

| 命令 | 作用 | 常用入口 |
| --- | --- | --- |
| `run` | 执行 Benchmark Definition | `--config`、`--set`、Direct CLI、`--help-config` |
| `stats` | 查看准备后数据的 token、turn 和 system prompt 分布 | `--config` 或 `--dataset-path` |
| `export` | 从 SQLite 导出结果或多 Run 对比 | `--trial-id`、`--run-id`、`--run-ids` |
| `sync` | 投递未完成的 MySQL outbox | `--db-file` 或 `--db-dir` |
| `web` | 启动本地 Web 控制面 | `--host`、`--port`、`--state-dir` |
| `tui` | 交互式 TUI Host（需 TTY） | `--config`、`--set`、合同路径 Direct CLI |

## 示例

```bash
uv run perf-benchmark run --config case.yaml
uv run perf-benchmark stats --config case.yaml --output stats.html
uv run perf-benchmark export --db results.db --run-id RUN_ID --format xlsx --output run.xlsx
uv run perf-benchmark sync --db-dir results
uv run perf-benchmark web --host 127.0.0.1 --port 8765
uv run perf-benchmark tui --config case.yaml --workload.concurrency=32
```

`run` 与 `tui` 共用合同路径 Direct CLI（YAML 字面量）：`--benchmark.*`、`--dataset.*` / `--workload.*` / `--protocol.*` / `--selection.*`、`--activation.<name>.*`、`--*-plugin`。优先级 Direct CLI > `--set` > YAML。`--dataset-profile` 与 `--concurrency 8,16,32` 拒绝。

所有命令都支持：`--debug`、`--log-file`、`--log-max-bytes`、`--log-backup-count`。

## TUI Host

`perf-benchmark tui` 是 Chassis Run Host，需 TTY（否则码 `2`）。`--config` 或空 Enter 走 Catalog 引导；composer 输入 `/` 列出全部内置指令。`/save [path]` 才写盘。Direct CLI 与 `run` 相同；live 条为 Exposition scrape 加 unofficial AM，SUMMARY / Sweep 对比只来自 Result Projection。

## 退出码

| 码 | 含义 |
| --- | --- |
| `0` | 成功 |
| `1` | 未分类运行错误 |
| `2` | CLI、YAML 或配置校验错误 |
| `3` | Run 完成，但质量或 sweep qualification 未通过 |
| `4` | 至少一个 Trial 未成功完成 |
| `130` | 用户中断 |

精确参数以当前二进制输出为准：

```bash
uv run perf-benchmark --help
uv run perf-benchmark run --help
uv run perf-benchmark export --help
```
