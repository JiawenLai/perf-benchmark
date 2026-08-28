# CLI

```text
perf-benchmark {run,stats,export,sync,observe,web,tui}
```

| 命令 | 作用 | 常用入口 |
| --- | --- | --- |
| `run` | 执行一份 Benchmark Definition | `--config`、`--set`、Direct CLI、`--help-config` |
| `stats` | 只做数据准备与分布统计 | `--config` 或 `--dataset-path` |
| `export` | 从 SQLite 导出 Trial / Run / 多 Run 对比 | `--db`，以及 `--trial-id` / `--run-id` / `--run-ids` 之一 |
| `sync` | 投递未完成的 MySQL outbox | `--db-file` 或 `--db-dir` |
| `observe` | scrape Observation Exposition `/metrics` | `--url`（默认 `http://127.0.0.1:9108/metrics`） |
| `web` | 本地 Web 控制面 | `--host`、`--port`、`--state-dir` |
| `tui` | TTY 上的 TUI Host | `--config`、`--set`、与 `run` 相同的 Direct CLI |

```bash
uv run perf-benchmark run --config case.yaml --workload.concurrency=32
uv run perf-benchmark stats --config case.yaml --output stats.html
uv run perf-benchmark export --db results.db --run-id RUN_ID --format xlsx --output run.xlsx
uv run perf-benchmark observe --url http://127.0.0.1:9108/metrics
uv run perf-benchmark tui --config case.yaml
```

`run` 与 `tui` 共用合同路径 Direct CLI：`--benchmark.*`、`--dataset.*` / `--workload.*` / `--protocol.*` / `--selection.*`、`--activation.<name>.*`、`--*-plugin`。优先级 Direct CLI > `--set` > YAML。`--dataset-profile` 与 `--concurrency 8,16,32` 拒绝。全部子命令支持 `--debug`、`--log-file`、`--log-max-bytes`、`--log-backup-count`。

## TUI Host

需 TTY（否则退出码 `2`）。启动后先打印与 README 相同的 logo（`PERF_TUI_ASCII=1` 时退化为 `perf-benchmark`），再进入 composer。输入 `/` 列出：`/perf-benchmark`、`/run`、`/edit`、`/save`、`/back`、`/new`、`/abort`、`/help`。`/save` 才写盘。live 条来自 Exposition scrape 与 unofficial AM；SUMMARY / Sweep 对比只来自 Result Projection。

## 退出码

| 码 | 含义 |
| --- | --- |
| `0` | 成功 |
| `1` | 未分类运行错误；`sync` 有投递失败时也是 `1` |
| `2` | CLI、YAML 或配置校验错误 |
| `3` | Run 完成，但质量或 sweep qualification 未通过 |
| `4` | 至少一个 Trial 未成功完成 |
| `130` | 用户中断 |

```bash
uv run perf-benchmark --help
uv run perf-benchmark run --help-config activations
```
